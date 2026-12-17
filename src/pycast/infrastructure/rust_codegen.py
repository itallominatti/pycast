"""Native Rust (Axum + Tokio + Serde + SQLx + Reqwest) code generator for PyCast."""

import json
import re

from pycast.application.validator import PATH_PARAM_PATTERN
from pycast.domain.ir import (
    AssignStmt,
    AttributeExpr,
    AugAssignStmt,
    BinaryExpr,
    CallExpr,
    CorsConfig,
    DictCompExpr,
    DictLiteralExpr,
    DjangoQuerySetExpr,
    EnumIR,
    ExprIR,
    ExprStmt,
    FieldIR,
    ForIterStmt,
    ForRangeStmt,
    FStringExpr,
    FunctionIR,
    GeneratorExpr,
    IfStmt,
    IndexExpr,
    LambdaExpr,
    ListCompExpr,
    ListLiteralExpr,
    LiteralExpr,
    MatchStmt,
    MethodCallExpr,
    ModelIR,
    ModuleIR,
    OrmColumnRefExpr,
    OrmFilterExpr,
    OrmSubqueryExpr,
    ParamIR,
    RaiseHttpExceptionStmt,
    ReturnStmt,
    RouteIR,
    SetCompExpr,
    SliceExpr,
    StatementIR,
    SubModuleIR,
    TraitIR,
    TryExceptStmt,
    UnaryExpr,
    VarDeclStmt,
    VarExpr,
    WhileStmt,
    WithStmt,
)
from pycast.domain.types import (
    DictType,
    ExternalType,
    ListType,
    LiteralType,
    ModelRefType,
    OptionalType,
    PrimitiveKind,
    PrimitiveType,
    PyType,
    SharedStateType,
    UnionType,
)
from pycast.infrastructure.project_emitter import CargoFeatures
from pycast.plugins.registry import PluginRegistry


def _escape_rust_string(value: str) -> str:
    """Safely encode a Python string as a quoted Rust string literal."""
    return json.dumps(value)


def _to_pascal_case(snake_name: str) -> str:
    """Convert snake_case identifier to PascalCase for Rust structs."""
    return "".join(part.capitalize() for part in snake_name.split("_") if part)


def _axum_route_path(fastapi_path: str) -> str:
    """Convert FastAPI '{param}' path placeholders to Axum 0.7 ':param' syntax."""
    return re.sub(PATH_PARAM_PATTERN, r":\1", fastapi_path)


def _collect_types(py_type: PyType, kinds: set[PrimitiveKind]) -> None:
    """Recursively collect all PrimitiveKind occurrences inside a PyType."""
    if isinstance(py_type, PrimitiveType):
        kinds.add(py_type.kind)
        return
    if isinstance(py_type, (OptionalType, SharedStateType)):
        _collect_types(py_type.inner, kinds)
        return
    if isinstance(py_type, ListType):
        _collect_types(py_type.element, kinds)
        return
    if isinstance(py_type, DictType):
        _collect_types(py_type.key, kinds)
        _collect_types(py_type.value, kinds)
        return
    if isinstance(py_type, UnionType):
        for variant in py_type.variants:
            _collect_types(variant, kinds)


class RustCodeGenerator:
    """Translates a validated PyCast ModuleIR into multi-module Rust source files."""

    def __init__(
        self,
        module: ModuleIR,
        db_backend: str = "sqlite",
        plugins: PluginRegistry | None = None,
    ) -> None:
        """Initialize generator with module metadata, DB backend, plugins, and symbol tables."""
        self._module = module
        self._db_backend = db_backend
        self._plugins = plugins or PluginRegistry.with_builtins()
        self._active_plugins = self._plugins.active_plugins(frozenset(module.imported_modules))
        self._models: dict[str, ModelIR] = {model.name: model for model in module.models}
        self._enums: dict[str, EnumIR] = {enum.name: enum for enum in module.enums}
        self._traits: dict[str, TraitIR] = {trait.name: trait for trait in module.traits}
        self._functions: dict[str, FunctionIR] = {func.name: func for func in module.functions}
        self._var_types: dict[str, PyType] = {}

    def _pool_rust_type(self) -> str:
        """Return sqlx pool Rust type matching configured db_backend."""
        return "sqlx::PgPool" if self._db_backend == "postgres" else "sqlx::SqlitePool"

    def _rust_type(self, py_type: PyType) -> str:
        """Resolve Rust type string taking db_backend into account."""
        if isinstance(py_type, PrimitiveType) and py_type.kind == PrimitiveKind.DATABASE:
            return self._pool_rust_type()
        return py_type.to_rust()

    def required_crates(self) -> CargoFeatures:
        """Analyze IR to determine exact Cargo crates required for compilation."""
        kinds: set[PrimitiveKind] = set()
        has_regex = False

        for model in self._module.models:
            for field in model.fields:
                _collect_types(field.py_type, kinds)
                if field.constraints.pattern is not None:
                    has_regex = True

        for func in self._module.functions:
            for param in func.params:
                _collect_types(param.py_type, kinds)
            _collect_types(func.return_type, kinds)

        for route in self._module.routes:
            for param in route.handler.params:
                _collect_types(param.py_type, kinds)
            _collect_types(route.handler.return_type, kinds)

        if PrimitiveKind.EMAIL_STR in kinds:
            has_regex = True

        extra_deps: dict[str, str] = {}
        for plugin in self._active_plugins:
            extra_deps.update(plugin.cargo_dependencies())

        return CargoFeatures(
            has_routes=bool(self._module.routes),
            has_cors=self._module.cors is not None,
            has_uuid=PrimitiveKind.UUID in kinds,
            has_datetime=PrimitiveKind.DATETIME in kinds or self._module.uses_chrono,
            has_decimal=PrimitiveKind.DECIMAL in kinds,
            has_regex=has_regex,
            has_httpx=self._module.uses_httpx,
            has_database=self._module.uses_database or PrimitiveKind.DATABASE in kinds,
            db_backend=self._db_backend,
            has_jwt=self._module.uses_jwt,
            has_multipart=self._module.uses_multipart or PrimitiveKind.UPLOAD_FILE in kinds,
            extra_deps=tuple(sorted(extra_deps.items())),
        )

    def generate_migrations_sql(self) -> str | None:
        """Generate SQL DDL migration script for all Django models.Model definitions."""
        statements: list[str] = []
        for model in self._module.models:
            if model.db_table is None:
                continue
            col_defs: list[str] = []
            for field in model.fields:
                is_opt = isinstance(field.py_type, OptionalType)
                inner = (
                    field.py_type.inner
                    if isinstance(field.py_type, OptionalType)
                    else field.py_type
                )
                sql_ty = self._sql_column_type(inner)
                pk = " PRIMARY KEY" if field.name == "id" else ""
                nullability = "" if is_opt or pk else " NOT NULL"
                col_defs.append(f"    {field.name} {sql_ty}{pk}{nullability}")
            cols_sql = ",\n".join(col_defs)
            statements.append(f"CREATE TABLE IF NOT EXISTS {model.db_table} (\n{cols_sql}\n);")
        if not statements:
            return None
        return "\n\n".join(statements) + "\n"

    def _sql_column_type(self, py_type: PyType) -> str:
        """Map PyCast PyType to SQL column type for Postgres or SQLite."""
        if isinstance(py_type, PrimitiveType):
            if self._db_backend == "postgres":
                pg_map = {
                    PrimitiveKind.INT: "BIGINT",
                    PrimitiveKind.FLOAT: "DOUBLE PRECISION",
                    PrimitiveKind.STR: "TEXT",
                    PrimitiveKind.EMAIL_STR: "TEXT",
                    PrimitiveKind.BOOL: "BOOLEAN",
                    PrimitiveKind.UUID: "UUID",
                    PrimitiveKind.DATETIME: "TIMESTAMPTZ",
                    PrimitiveKind.DECIMAL: "NUMERIC",
                }
                return pg_map.get(py_type.kind, "TEXT")
            sqlite_map = {
                PrimitiveKind.INT: "INTEGER",
                PrimitiveKind.FLOAT: "REAL",
                PrimitiveKind.STR: "TEXT",
                PrimitiveKind.EMAIL_STR: "TEXT",
                PrimitiveKind.BOOL: "INTEGER",
                PrimitiveKind.UUID: "TEXT",
                PrimitiveKind.DATETIME: "TEXT",
                PrimitiveKind.DECIMAL: "TEXT",
            }
            return sqlite_map.get(py_type.kind, "TEXT")
        return "TEXT"

    def generate_submodules(self) -> dict[str, str]:
        """Emit each imported local Python module as a dedicated Rust submodule file."""
        files: dict[str, str] = {}
        for sub in self._module.submodules:
            files[sub.name] = self._emit_submodule(sub)
        return files

    def _emit_submodule(self, sub: SubModuleIR) -> str:
        """Emit a standalone Rust submodule file (src/<name>.rs)."""
        sections: list[str] = ["#[allow(unused_imports)]\nuse super::*;"]
        for enum in sub.enums:
            sections.append(self._emit_enum(enum))
        for model in sub.models:
            sections.append(self._emit_model(model))
        for func in sub.functions:
            sections.append(self._emit_function(func, public=True))
        return "\n\n".join(sections) + "\n"

    def generate_main_rs(self) -> str:
        """Generate complete src/main.rs for an Axum web server or binary."""
        sections: list[str] = ["#![allow(unused_imports, unused_parens, dead_code, unused_mut)]"]
        sections.append(self._emit_imports())

        if self._module.submodules:
            mod_lines = []
            for sub in self._module.submodules:
                mod_lines.append(f"pub mod {sub.name};")
                exported = [
                    *[e.name for e in sub.enums],
                    *[m.name for m in sub.models],
                    *[f.name for f in sub.functions],
                ]
                if exported:
                    mod_lines.append(f"pub use {sub.name}::{{{', '.join(exported)}}};")
            sections.append("\n".join(mod_lines))

        if self._module.routes:
            sections.append(self._emit_app_error())
            if any(route.page_size is not None for route in self._module.routes):
                sections.append(self._emit_paginated_response_struct())

        if self._module.uses_jwt:
            sections.append(self._emit_jwt_helper())

        for perm in self._module.permissions:
            sections.append(self._emit_permission_fn(perm))

        for plugin in self._active_plugins:
            helper = plugin.rust_helpers()
            if helper:
                sections.append(helper)

        shared_state_type = self._find_shared_state_inner()
        if (
            self._module.uses_database
            or shared_state_type is not None
            or self._module.uses_throttle
        ):
            sections.append(self._emit_app_state(shared_state_type))
        if self._module.uses_throttle:
            sections.append(self._emit_throttle_helper())

        for enum in self._module.enums:
            if enum.source_module is None:
                sections.append(self._emit_enum(enum))

        for trait in self._module.traits:
            sections.append(self._emit_trait(trait))

        for model in self._module.models:
            if model.source_module is None:
                sections.append(self._emit_model(model))

        for func in self._module.functions:
            if func.source_module is None:
                sections.append(self._emit_function(func, public=False))

        for route in self._module.routes:
            sections.append(self._emit_route(route, shared_state_type))

        sections.append(self._emit_main_fn(shared_state_type))
        return "\n\n".join(section for section in sections if section) + "\n"

    def _find_shared_state_inner(self) -> PyType | None:
        """Find the inner type T if any route uses SharedState[T]."""
        for route in self._module.routes:
            for param in route.handler.params:
                if isinstance(param.py_type, SharedStateType):
                    return param.py_type.inner
        return None

    def _emit_imports(self) -> str:
        """Emit Rust use declarations required by the module."""
        lines: list[str] = []
        if self._module.routes:
            lines.append(
                "use axum::{\n"
                "    extract::{Path, Query, State},\n"
                "    http::{HeaderMap, HeaderName, HeaderValue, Method, StatusCode},\n"
                "    response::{IntoResponse, Response},\n"
                "    routing::{delete, get, patch, post, put},\n"
                "    Json, Router,\n"
                "};"
            )
        if self._module.cors is not None:
            lines.append("use tower_http::cors::{Any, CorsLayer};")
        for plugin in self._active_plugins:
            lines.extend(plugin.rust_imports())
        if self._module.models or self._module.enums or self._module.routes:
            lines.append("use serde::{Deserialize, Serialize};")
        lines.append("use std::collections::HashMap;")
        return "\n".join(lines)

    @staticmethod
    def _emit_paginated_response_struct() -> str:
        """Emit DRF-compatible PaginatedResponse<T> wrapper struct."""
        return (
            "#[derive(Debug, Clone, Serialize, Deserialize)]\n"
            "pub struct PaginatedResponse<T> {\n"
            "    pub count: i64,\n"
            "    pub page: i64,\n"
            "    pub page_size: i64,\n"
            "    pub results: Vec<T>,\n"
            "}"
        )

    def _emit_permission_fn(self, perm: object) -> str:
        """Emit Rust guard function for a custom DRF BasePermission subclass."""
        from pycast.domain.ir import PermissionIR

        assert isinstance(perm, PermissionIR)
        previous_scope = self._var_types
        self._var_types = {"__req_user": PrimitiveType(PrimitiveKind.STR)}
        try:
            body = self._emit_statements(perm.func.body, indent=1, route_context=None)
        finally:
            self._var_types = previous_scope
        return f"fn {perm.func.name}(__req_user: String) -> bool {{\n{body}\n}}"

    def generate_pyo3_lib_rs(self, crate_name: str) -> str:
        """Generate a native PyO3 extension module (src/lib.rs) importable by Python."""
        from pycast.infrastructure.project_emitter import sanitize_crate_name

        safe_mod = sanitize_crate_name(crate_name)
        sections: list[str] = [
            "#![allow(unused_imports, unused_parens, dead_code, unused_mut)]",
            "use pyo3::prelude::*;\nuse std::collections::HashMap;",
        ]

        py_classes: list[str] = []
        py_fns: list[str] = []

        for model in self._module.models:
            py_classes.append(model.name)
            field_lines = [
                f"    pub {f.name}: {self._rust_type(f.py_type)}," for f in model.fields
            ]
            new_params = ", ".join(
                f"{f.name}: {self._rust_type(f.py_type)}" for f in model.fields
            )
            new_inits = ", ".join(f.name for f in model.fields)
            method_blocks = [
                f"    #[new]\n    pub fn new({new_params}) -> Self {{\n"
                f"        Self {{ {new_inits} }}\n    }}"
            ]
            for method in model.methods:
                m_params = ", ".join(
                    f"{p.name}: {self._rust_type(p.py_type)}" for p in method.params
                )
                sep = ", " if m_params else ""
                previous_scope = self._var_types
                self._var_types = {
                    **{f.name: f.py_type for f in model.fields},
                    **{p.name: p.py_type for p in method.params},
                }
                try:
                    m_body = self._emit_statements(method.body, indent=2, route_context=None)
                finally:
                    self._var_types = previous_scope
                ret_ty = self._rust_type(method.return_type)
                method_blocks.append(
                    f"    pub fn {method.name}(&self{sep}{m_params}) -> {ret_ty} {{\n"
                    f"{m_body}\n    }}"
                )

            sections.append(
                "#[pyclass(get_all, set_all)]\n"
                "#[derive(Debug, Clone, Default)]\n"
                f"pub struct {model.name} {{\n"
                f"{chr(10).join(field_lines)}\n"
                "}\n\n"
                "#[pymethods]\n"
                f"impl {model.name} {{\n"
                + "\n\n".join(method_blocks)
                + "\n}"
            )

        for func in self._module.functions:
            py_fns.append(func.name)
            sections.append(f"#[pyfunction]\n{self._emit_function(func, public=True)}")

        reg_lines: list[str] = []
        for cls_name in py_classes:
            reg_lines.append(f"    m.add_class::<{cls_name}>()?;")
        for fn_name in py_fns:
            reg_lines.append(f"    m.add_function(wrap_pyfunction!({fn_name}, m)?)?;")
        reg_block = "\n".join(reg_lines)
        sections.append(
            "#[pymodule]\n"
            f"fn {safe_mod}(m: &Bound<'_, PyModule>) -> PyResult<()> {{\n"
            f"{reg_block}\n"
            "    Ok(())\n"
            "}"
        )
        return "\n\n".join(sections) + "\n"

    @staticmethod
    def _emit_app_error() -> str:
        """Emit standard AppError type matching FastAPI HTTPException responses."""
        return (
            "#[derive(Debug)]\n"
            "pub struct AppError {\n"
            "    pub status: StatusCode,\n"
            "    pub detail: String,\n"
            "}\n\n"
            "impl AppError {\n"
            "    pub fn new(status: StatusCode, detail: impl Into<String>) -> Self {\n"
            "        Self {\n"
            "            status,\n"
            "            detail: detail.into(),\n"
            "        }\n"
            "    }\n"
            "}\n\n"
            "impl IntoResponse for AppError {\n"
            "    fn into_response(self) -> Response {\n"
            "        let body = serde_json::json!({ \"detail\": self.detail });\n"
            "        (self.status, Json(body)).into_response()\n"
            "    }\n"
            "}"
        )

    @staticmethod
    def _emit_jwt_helper() -> str:
        """Emit HS256 JWT verification helper using jsonwebtoken crate."""
        return (
            "#[derive(Debug, Deserialize)]\n"
            "struct PyCastJwtClaims {\n"
            "    sub: String,\n"
            "}\n\n"
            "pub fn pycast_verify_jwt(\n"
            "    token: String,\n"
            "    secret: String,\n"
            ") -> Result<String, AppError> {\n"
            "    let validation = jsonwebtoken::Validation::new(jsonwebtoken::Algorithm::HS256);\n"
            "    let data = jsonwebtoken::decode::<PyCastJwtClaims>(\n"
            "        &token,\n"
            "        &jsonwebtoken::DecodingKey::from_secret(secret.as_bytes()),\n"
            "        &validation,\n"
            "    )\n"
            '    .map_err(|_| AppError::new(StatusCode::UNAUTHORIZED, "Invalid JWT token"))?;\n'
            "    Ok(data.claims.sub)\n"
            "}"
        )

    @staticmethod
    def _emit_throttle_helper() -> str:
        """Emit thread-safe fixed-window per-minute rate limiter returning HTTP 429."""
        return (
            "pub fn pycast_check_throttle(\n"
            "    store: &std::sync::Arc<std::sync::Mutex<HashMap<String, (u64, u64)>>>,\n"
            "    key: &str,\n"
            "    limit_rpm: u64,\n"
            ") -> Result<(), AppError> {\n"
            "    let now_min = std::time::SystemTime::now()\n"
            "        .duration_since(std::time::UNIX_EPOCH)\n"
            "        .map(|d| d.as_secs() / 60)\n"
            "        .unwrap_or(0);\n"
            "    let mut map = store.lock().unwrap();\n"
            "    let entry = map.entry(key.to_string()).or_insert((now_min, 0));\n"
            "    if entry.0 != now_min {\n"
            "        *entry = (now_min, 1);\n"
            "        return Ok(());\n"
            "    }\n"
            "    if entry.1 >= limit_rpm {\n"
            "        return Err(AppError::new(\n"
            '            StatusCode::TOO_MANY_REQUESTS, "Request was throttled."\n'
            "        ));\n"
            "    }\n"
            "    entry.1 += 1;\n"
            "    Ok(())\n"
            "}"
        )

    def _emit_app_state(self, shared_state_inner: PyType | None) -> str:
        """Emit Axum application state holding Database pool, SharedState, and/or Throttle."""
        fields: list[str] = []
        if self._module.uses_database:
            fields.append(f"    pub db: {self._pool_rust_type()},")
        if shared_state_inner is not None:
            rust_inner = shared_state_inner.to_rust()
            state_ty = f"std::sync::Arc<tokio::sync::RwLock<{rust_inner}>>"
            fields.append(f"    pub shared_state: {state_ty},")
        if self._module.uses_throttle:
            throttle_ty = "std::sync::Arc<std::sync::Mutex<HashMap<String, (u64, u64)>>>"
            fields.append(f"    pub throttle: {throttle_ty},")
        body = "\n".join(fields)
        return f"#[derive(Clone)]\npub struct PyCastAppState {{\n{body}\n}}"

    def _emit_trait(self, trait: TraitIR) -> str:
        """Emit a Rust pub trait from a Python ABC or Protocol interface."""
        method_sigs: list[str] = []
        for m in trait.methods:
            params = ", ".join(f"{p.name}: {self._rust_type(p.py_type)}" for p in m.params)
            sep = ", " if params else ""
            ret = self._rust_type(m.return_type)
            method_sigs.append(f"    fn {m.name}(&self{sep}{params}) -> {ret};")
        body = "\n".join(method_sigs)
        return f"pub trait {trait.name} {{\n{body}\n}}"

    @staticmethod
    def _emit_enum(enum: EnumIR) -> str:
        """Emit a Rust serde enum matching a Python Enum class."""
        variant_lines: list[str] = []
        for index, variant in enumerate(enum.variants):
            if index == 0:
                variant_lines.append("    #[default]")
            if isinstance(variant.value, str):
                variant_lines.append(f"    #[serde(rename = {_escape_rust_string(variant.value)})]")
            variant_lines.append(f"    {variant.name},")
        body = "\n".join(variant_lines)
        derive_default = ", Default" if enum.variants else ""
        return (
            f"#[derive(Debug, Clone{derive_default}, PartialEq, Eq, Serialize, Deserialize)]\n"
            f"pub enum {enum.name} {{\n"
            f"{body}\n"
            "}"
        )

    def _emit_model(self, model: ModelIR) -> str:
        """Emit a Rust struct, default helpers, BaseSettings loader, and validate()."""
        parts: list[str] = []
        default_fns: list[str] = []
        field_lines: list[str] = []

        for field in model.fields:
            if field.default is not None:
                if (
                    isinstance(field.py_type, OptionalType)
                    and isinstance(field.default, LiteralExpr)
                    and field.default.value is None
                ):
                    field_lines.append("    #[serde(default)]")
                else:
                    fn_name = f"default_{model.name.lower()}_{field.name}"
                    field_lines.append(f'    #[serde(default = "{fn_name}")]')
                    default_expr = self._emit_typed_expr(field.default, field.py_type)
                    default_fns.append(
                        f"fn {fn_name}() -> {field.py_type.to_rust()} {{\n"
                        f"    {default_expr}\n"
                        f"}}"
                    )
            field_lines.append(f"    pub {field.name}: {field.py_type.to_rust()},")

        struct_body = "\n".join(field_lines)
        sql_safe = self._module.uses_database and self._is_sql_row_model(model)
        from_row = ", sqlx::FromRow" if sql_safe else ""
        parts.append(
            f"#[derive(Debug, Clone, Default, Serialize, Deserialize{from_row})]\n"
            f"pub struct {model.name} {{\n"
            f"{struct_body}\n"
            f"}}"
        )

        if default_fns:
            parts.extend(default_fns)

        if model.is_settings:
            parts.append(self._emit_settings_from_env(model))

        if model.computed_methods or model.methods:
            trait_bases = [b for b in model.base_models if b in self._traits]
            trait_method_names = {
                tm.name for b in trait_bases for tm in self._traits[b].methods
            }
            inherent_blocks: list[str] = []
            for computed in model.computed_methods:
                fn = computed.func
                previous_scope = self._var_types
                self._var_types = {f.name: f.py_type for f in model.fields}
                try:
                    body = self._emit_statements(fn.body, indent=2, route_context=None)
                finally:
                    self._var_types = previous_scope
                ret_ty = self._rust_type(fn.return_type)
                inherent_blocks.append(
                    f"    pub fn {fn.name}(&self) -> {ret_ty} {{\n{body}\n    }}"
                )
            trait_impl_methods: dict[str, list[str]] = {b: [] for b in trait_bases}
            for method in model.methods:
                async_kw = "async " if method.is_async else ""
                m_params = ", ".join(
                    f"{p.name}: {self._rust_type(p.py_type)}" for p in method.params
                )
                is_static = method.decorator_kind in {"staticmethod", "classmethod"}
                if is_static:
                    sig_params = m_params
                else:
                    sep = ", " if m_params else ""
                    sig_params = f"&self{sep}{m_params}"
                previous_scope = self._var_types
                self._var_types = {
                    **{f.name: f.py_type for f in model.fields},
                    **{p.name: p.py_type for p in method.params},
                }
                try:
                    body = self._emit_statements(method.body, indent=2, route_context=None)
                finally:
                    self._var_types = previous_scope
                ret_ty = self._rust_type(method.return_type)
                if method.name in trait_method_names:
                    for b in trait_bases:
                        if any(tm.name == method.name for tm in self._traits[b].methods):
                            trait_impl_methods[b].append(
                                f"    fn {method.name}({sig_params}) -> {ret_ty} {{\n"
                                f"{body}\n    }}"
                            )
                else:
                    inherent_blocks.append(
                        f"    pub {async_kw}fn {method.name}({sig_params}) -> {ret_ty} {{\n"
                        f"{body}\n    }}"
                    )
            if inherent_blocks:
                parts.append(f"impl {model.name} {{\n" + "\n\n".join(inherent_blocks) + "\n}")
            for trait_name, blocks in trait_impl_methods.items():
                if blocks:
                    parts.append(
                        f"impl {trait_name} for {model.name} {{\n"
                        + "\n\n".join(blocks)
                        + "\n}"
                    )

        if self._module.routes:
            parts.append(self._emit_model_validation(model))

        return "\n\n".join(parts)

    def _emit_settings_from_env(self, model: ModelIR) -> str:
        """Emit Rust from_env() loader for Pydantic BaseSettings models."""
        field_inits: list[str] = []
        for field in model.fields:
            env_key = _escape_rust_string(field.name.upper())
            default_code = (
                self._emit_typed_expr(field.default, field.py_type)
                if field.default is not None
                else "Default::default()"
            )
            loader = self._emit_env_field_loader(env_key, field.py_type, default_code)
            field_inits.append(f"            {field.name}: {loader},")

        fields_block = "\n".join(field_inits)
        return (
            f"impl {model.name} {{\n"
            f"    pub fn from_env() -> Self {{\n"
            f"        Self {{\n"
            f"{fields_block}\n"
            f"        }}\n"
            f"    }}\n"
            f"}}"
        )

    @staticmethod
    def _emit_env_field_loader(env_key: str, py_type: PyType, default_code: str) -> str:
        """Emit std::env::var expression parsed into the target Rust primitive type."""
        if isinstance(py_type, OptionalType):
            if isinstance(py_type.inner, PrimitiveType) and py_type.inner.kind == PrimitiveKind.STR:
                return f"std::env::var({env_key}).ok().or_else(|| {default_code})"
            return (
                f"std::env::var({env_key}).ok()"
                f".and_then(|v| v.parse().ok())"
                f".or_else(|| {default_code})"
            )
        if isinstance(py_type, PrimitiveType) and py_type.kind == PrimitiveKind.STR:
            return f"std::env::var({env_key}).unwrap_or_else(|_| {default_code})"
        return (
            f"std::env::var({env_key}).ok()"
            f".and_then(|v| v.parse().ok())"
            f".unwrap_or_else(|| {default_code})"
        )

    @staticmethod
    def _is_sql_row_model(model: ModelIR) -> bool:
        """Return True if all fields of a model are directly compatible with sqlx::FromRow."""
        if model.is_settings or not model.fields:
            return False
        sql_primitives = {
            PrimitiveKind.INT,
            PrimitiveKind.FLOAT,
            PrimitiveKind.STR,
            PrimitiveKind.BOOL,
            PrimitiveKind.EMAIL_STR,
        }
        for field in model.fields:
            inner = (
                field.py_type.inner
                if isinstance(field.py_type, OptionalType)
                else field.py_type
            )
            if not isinstance(inner, PrimitiveType) or inner.kind not in sql_primitives:
                return False
        return True

    def _emit_model_validation(self, model: ModelIR) -> str:
        """Emit Rust runtime validation for Field, EmailStr, Literal, and validators."""
        checks: list[str] = []
        for field in model.fields:
            checks.extend(self._emit_field_checks(field))
        for validator in model.validators:
            val_fn_name = f"validate_{model.name.lower()}_{validator.func.name}"
            checks.append(f"        let _ = {val_fn_name}(self.{validator.field_name}.clone());")

        validator_helpers = [
            self._emit_function(
                FunctionIR(
                    name=f"validate_{model.name.lower()}_{val.func.name}",
                    params=val.func.params,
                    return_type=val.func.return_type,
                    body=val.func.body,
                    is_async=False,
                ),
                public=False,
            )
            for val in model.validators
        ]

        if not checks:
            impl_block = (
                f"impl {model.name} {{\n"
                f"    pub fn validate(&self) -> Result<(), AppError> {{\n"
                f"        Ok(())\n"
                f"    }}\n"
                f"}}"
            )
        else:
            body = "\n".join(checks)
            impl_block = (
                f"impl {model.name} {{\n"
                f"    pub fn validate(&self) -> Result<(), AppError> {{\n"
                f"{body}\n"
                f"        Ok(())\n"
                f"    }}\n"
                f"}}"
            )

        if validator_helpers:
            return "\n\n".join([*validator_helpers, impl_block])
        return impl_block

    def _emit_field_checks(self, field: FieldIR) -> list[str]:
        """Generate validation checks for a single model field."""
        checks: list[str] = []
        target_type = field.py_type
        is_optional = isinstance(target_type, OptionalType)
        inner_type = target_type.inner if isinstance(target_type, OptionalType) else target_type
        accessor = "value" if is_optional else f"self.{field.name}"
        indent = "            " if is_optional else "        "

        inner_checks: list[str] = []
        err_prefix = f"{indent}    return Err(AppError::new(StatusCode::UNPROCESSABLE_ENTITY, "
        if isinstance(inner_type, ModelRefType) and inner_type.name in self._models:
            inner_checks.append(f"{indent}{accessor}.validate()?;")
        if isinstance(inner_type, PrimitiveType) and inner_type.kind == PrimitiveKind.EMAIL_STR:
            email_pat = _escape_rust_string(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
            email_msg = _escape_rust_string(f"Field '{field.name}' must be a valid email address")
            inner_checks.append(
                f"{indent}let re_email_{field.name} = regex::Regex::new({email_pat}).unwrap();\n"
                f"{indent}if !re_email_{field.name}.is_match(&{accessor}) {{\n"
                f"{err_prefix}{email_msg}));\n"
                f"{indent}}}"
            )
        if isinstance(inner_type, LiteralType):
            allowed = ", ".join(_escape_rust_string(v) for v in inner_type.values)
            lit_msg = _escape_rust_string(
                f"Field '{field.name}' must be one of: {', '.join(inner_type.values)}"
            )
            inner_checks.append(
                f"{indent}if ![{allowed}].contains(&{accessor}.as_str()) {{\n"
                f"{err_prefix}{lit_msg}));\n"
                f"{indent}}}"
            )

        constraints = field.constraints
        if constraints.has_any():
            if constraints.gt is not None:
                val = self._format_numeric_bound(constraints.gt, inner_type)
                msg = _escape_rust_string(f"Field '{field.name}' must be > {constraints.gt}")
                inner_checks.append(
                    f"{indent}if !({accessor} > {val}) {{\n{err_prefix}{msg}));\n{indent}}}"
                )
            if constraints.ge is not None:
                val = self._format_numeric_bound(constraints.ge, inner_type)
                msg = _escape_rust_string(f"Field '{field.name}' must be >= {constraints.ge}")
                inner_checks.append(
                    f"{indent}if !({accessor} >= {val}) {{\n{err_prefix}{msg}));\n{indent}}}"
                )
            if constraints.lt is not None:
                val = self._format_numeric_bound(constraints.lt, inner_type)
                msg = _escape_rust_string(f"Field '{field.name}' must be < {constraints.lt}")
                inner_checks.append(
                    f"{indent}if !({accessor} < {val}) {{\n{err_prefix}{msg}));\n{indent}}}"
                )
            if constraints.le is not None:
                val = self._format_numeric_bound(constraints.le, inner_type)
                msg = _escape_rust_string(f"Field '{field.name}' must be <= {constraints.le}")
                inner_checks.append(
                    f"{indent}if !({accessor} <= {val}) {{\n{err_prefix}{msg}));\n{indent}}}"
                )
            if constraints.min_length is not None:
                msg = _escape_rust_string(
                    f"Field '{field.name}' length must be >= {constraints.min_length}"
                )
                inner_checks.append(
                    f"{indent}if {accessor}.chars().count() < {constraints.min_length} {{\n"
                    f"{err_prefix}{msg}));\n"
                    f"{indent}}}"
                )
            if constraints.max_length is not None:
                msg = _escape_rust_string(
                    f"Field '{field.name}' length must be <= {constraints.max_length}"
                )
                inner_checks.append(
                    f"{indent}if {accessor}.chars().count() > {constraints.max_length} {{\n"
                    f"{err_prefix}{msg}));\n"
                    f"{indent}}}"
                )
            if constraints.pattern is not None:
                pat = _escape_rust_string(constraints.pattern)
                msg = _escape_rust_string(
                    f"Field '{field.name}' does not match pattern '{constraints.pattern}'"
                )
                inner_checks.append(
                    f"{indent}let re_{field.name} = regex::Regex::new({pat}).unwrap();\n"
                    f"{indent}if !re_{field.name}.is_match(&{accessor}) {{\n"
                    f"{err_prefix}{msg}));\n"
                    f"{indent}}}"
                )

        if not inner_checks:
            return checks

        if is_optional:
            nested = "\n".join(inner_checks)
            checks.append(
                f"        if let Some(ref value) = self.{field.name} {{\n"
                f"{nested}\n"
                f"        }}"
            )
            return checks

        checks.extend(inner_checks)
        return checks

    @staticmethod
    def _format_numeric_bound(value: int | float, py_type: PyType) -> str:
        """Format numeric literal matching i64 or f64 Rust type."""
        if isinstance(py_type, PrimitiveType) and py_type.kind == PrimitiveKind.FLOAT:
            return f"{float(value)}"
        return f"{int(value)}"

    def _emit_function(self, func: FunctionIR, public: bool) -> str:
        """Emit a standalone Rust function."""
        pub_kw = "pub " if public else ""
        async_kw = "async " if func.is_async else ""
        params = ", ".join(
            f"{param.name}: {self._rust_type(param.py_type)}" for param in func.params
        )
        ret = self._rust_type(func.return_type)
        previous_scope = self._var_types
        self._var_types = {param.name: param.py_type for param in func.params}
        try:
            body = self._emit_statements(func.body, indent=1, route_context=None)
        finally:
            self._var_types = previous_scope
        return f"{pub_kw}{async_kw}fn {func.name}({params}) -> {ret} {{\n{body}\n}}"

    def _emit_route(self, route: RouteIR, shared_state_inner: PyType | None) -> str:
        """Emit an Axum route handler with path, query, header, state, depends, and body."""
        handler = route.handler
        path_param_names = PATH_PARAM_PATTERN.findall(route.path)
        path_param_set = set(path_param_names)

        path_params: list[ParamIR] = []
        body_param: ParamIR | None = None
        query_params: list[ParamIR] = []
        header_params: list[ParamIR] = []
        cookie_params: list[ParamIR] = []
        depends_params: list[ParamIR] = []
        db_param: ParamIR | None = None
        state_param: ParamIR | None = None
        upload_param: ParamIR | None = None

        for param in handler.params:
            if param.depends_on is not None:
                depends_params.append(param)
            elif param.is_header:
                header_params.append(param)
            elif param.is_cookie:
                cookie_params.append(param)
            elif isinstance(param.py_type, SharedStateType):
                state_param = param
            elif (
                isinstance(param.py_type, PrimitiveType)
                and param.py_type.kind == PrimitiveKind.DATABASE
            ):
                db_param = param
            elif (
                isinstance(param.py_type, PrimitiveType)
                and param.py_type.kind == PrimitiveKind.BACKGROUND_TASKS
            ):
                continue
            elif (
                isinstance(param.py_type, PrimitiveType)
                and param.py_type.kind == PrimitiveKind.UPLOAD_FILE
            ):
                upload_param = param
            elif param.name in path_param_set:
                path_params.append(param)
            elif isinstance(param.py_type, ModelRefType) and param.py_type.name in self._models:
                body_param = param
            else:
                query_params.append(param)

        ordered_path_params = [
            next(p for p in path_params if p.name == name) for name in path_param_names
        ]

        sections: list[str] = []
        extractors: list[str] = []
        prelude_lines: list[str] = []

        needs_dep_state = any(self._dep_needs_state(dep) for dep in depends_params)
        needs_dep_headers = any(self._dep_needs_headers(dep) for dep in depends_params)

        needs_state = (
            self._module.uses_database
            or shared_state_inner is not None
            or self._module.uses_throttle
        )
        if needs_state and (
            db_param is not None
            or state_param is not None
            or needs_dep_state
            or route.throttle_rpm is not None
            or self._module.uses_database
        ):
            extractors.append("State(pycast_state): State<PyCastAppState>")
            if route.throttle_rpm is not None:
                route_key = _escape_rust_string(handler.name)
                prelude_lines.append(
                    f"    pycast_check_throttle(&pycast_state.throttle, {route_key}, "
                    f"{route.throttle_rpm})?;"
                )
            if db_param is not None:
                prelude_lines.append(f"    let {db_param.name} = pycast_state.db.clone();")
            elif self._module.uses_database:
                prelude_lines.append("    let __pycast_db = pycast_state.db.clone();")
            if state_param is not None:
                prelude_lines.append(
                    f"    let {state_param.name} = pycast_state.shared_state.clone();"
                )

        if len(ordered_path_params) == 1:
            param = ordered_path_params[0]
            extractors.append(f"Path({param.name}): Path<{param.py_type.to_rust()}>")
        elif len(ordered_path_params) > 1:
            names = ", ".join(param.name for param in ordered_path_params)
            types = ", ".join(param.py_type.to_rust() for param in ordered_path_params)
            extractors.append(f"Path(({names})): Path<({types})>")

        if (
            header_params
            or cookie_params
            or needs_dep_headers
            or route.requires_auth
            or route.uses_request_user
            or route.uses_request_meta
        ):
            extractors.append("headers: HeaderMap")
            if route.requires_auth:
                prelude_lines.append(
                    '    let __auth_raw = headers.get("authorization")'
                    ".and_then(|v| v.to_str().ok())\n"
                    '        .and_then(|s| s.strip_prefix("Bearer "))\n'
                    '        .ok_or_else(|| AppError::new(StatusCode::UNAUTHORIZED, '
                    '"Authentication credentials were not provided."))?;\n'
                    '    let __jwt_secret = std::env::var("JWT_SECRET")'
                    '.unwrap_or_else(|_| "dev-secret".to_string());\n'
                    "    let __req_user: String = "
                    "pycast_verify_jwt(__auth_raw.to_string(), __jwt_secret)?;"
                )
            elif route.uses_request_user:
                prelude_lines.append(
                    '    let __jwt_secret = std::env::var("JWT_SECRET")'
                    '.unwrap_or_else(|_| "dev-secret".to_string());\n'
                    '    let __req_user: String = headers.get("authorization")'
                    ".and_then(|v| v.to_str().ok())\n"
                    '        .and_then(|s| s.strip_prefix("Bearer "))\n'
                    "        .and_then(|t| "
                    "pycast_verify_jwt(t.to_string(), __jwt_secret).ok())\n"
                    '        .unwrap_or_else(|| "anonymous".to_string());'
                )
            if route.uses_request_meta:
                prelude_lines.append(
                    "    let __req_meta: HashMap<String, String> = headers.iter()\n"
                    "        .filter_map(|(k, v)| v.to_str().ok().map(|s| (\n"
                    '            format!("HTTP_{}", k.as_str().to_uppercase().replace("-", "_")),\n'
                    "            s.to_string(),\n"
                    "        )))\n"
                    "        .collect();"
                )
            for param in header_params:
                prelude_lines.append(self._emit_header_extract(param))
            for param in cookie_params:
                prelude_lines.append(self._emit_cookie_extract(param))

        for perm_name in route.custom_permissions:
            prelude_lines.append(
                f"    if !perm_{perm_name.lower()}(__req_user.clone()) {{\n"
                "        return Err(AppError::new(\n"
                '            StatusCode::FORBIDDEN, "Permission denied."\n'
                "        ));\n"
                "    }"
            )

        if route.uses_request_query_params:
            extractors.append("Query(__req_query): Query<HashMap<String, String>>")
        elif query_params:
            query_struct_name = f"{_to_pascal_case(handler.name)}Query"
            sections.append(self._emit_query_struct(query_struct_name, query_params))
            extractors.append(f"Query(query): Query<{query_struct_name}>")
            for param in query_params:
                prelude_lines.append(f"    let {param.name} = query.{param.name};")

        if upload_param is not None:
            extractors.append("mut pycast_multipart: axum::extract::Multipart")
            prelude_lines.append(
                f"    let mut {upload_param.name}: Vec<u8> = Vec::new();\n"
                "    if let Ok(Some(field)) = pycast_multipart.next_field().await {\n"
                "        if let Ok(bytes) = field.bytes().await {\n"
                f"            {upload_param.name} = bytes.to_vec();\n"
                "        }\n"
                "    }"
            )

        if body_param is not None:
            extractors.append(
                f"Json({body_param.name}): Json<{body_param.py_type.to_rust()}>"
            )
            prelude_lines.append(f"    {body_param.name}.validate()?;")

        emitted_deps: set[str] = set()
        for dep in depends_params:
            prelude_lines.extend(self._emit_depends_chain(dep, emitted_deps))

        return_sig = self._route_return_signature(route)
        previous_scope = self._var_types
        self._var_types = {param.name: param.py_type for param in handler.params}
        try:
            body_lines = self._emit_statements(handler.body, indent=1, route_context=route)
        finally:
            self._var_types = previous_scope
        full_body = "\n".join(prelude_lines + ([body_lines] if body_lines else []))

        extractor_str = ", ".join(extractors)
        sections.append(
            f"async fn {handler.name}({extractor_str}) -> {return_sig} {{\n"
            f"{full_body}\n"
            f"}}"
        )
        return "\n\n".join(sections)

    @staticmethod
    def _emit_header_extract(param: ParamIR) -> str:
        """Emit HeaderMap extraction for a required or optional Header parameter."""
        header_key = (param.header_alias or param.name.replace("_", "-")).lower()
        escaped_key = _escape_rust_string(header_key)
        if isinstance(param.py_type, OptionalType):
            return (
                f"    let {param.name}: Option<String> = headers.get({escaped_key})"
                ".and_then(|v| v.to_str().ok()).map(|s| s.to_string());"
            )
        missing_msg = _escape_rust_string(f"Missing required header '{header_key}'")
        return (
            f"    let {param.name}: String = headers.get({escaped_key})"
            ".and_then(|v| v.to_str().ok()).map(|s| s.to_string())"
            f".ok_or_else(|| AppError::new(StatusCode::BAD_REQUEST, {missing_msg}))?;"
        )

    @staticmethod
    def _emit_cookie_extract(param: ParamIR) -> str:
        """Emit Cookie header parsing for a required or optional Cookie parameter."""
        cookie_key = param.cookie_alias or param.name
        escaped_prefix = _escape_rust_string(f"{cookie_key}=")
        finder = (
            'headers.get("cookie").and_then(|v| v.to_str().ok()).and_then(|raw| '
            f"raw.split(';').map(|s| s.trim()).find_map(|p| p.strip_prefix({escaped_prefix}))"
            ").map(|s| s.to_string())"
        )
        if isinstance(param.py_type, OptionalType):
            return f"    let {param.name}: Option<String> = {finder};"
        missing_msg = _escape_rust_string(f"Missing required cookie '{cookie_key}'")
        return (
            f"    let {param.name}: String = {finder}"
            f".ok_or_else(|| AppError::new(StatusCode::BAD_REQUEST, {missing_msg}))?;"
        )

    def _dep_needs_state(self, dep: ParamIR) -> bool:
        """Return True if a Depends provider chain requires PyCastAppState."""
        provider = self._functions.get(dep.depends_on or "")
        if provider is None:
            return False
        for p in provider.params:
            if isinstance(p.py_type, SharedStateType) or (
                isinstance(p.py_type, PrimitiveType) and p.py_type.kind == PrimitiveKind.DATABASE
            ):
                return True
            if p.depends_on is not None and self._dep_needs_state(p):
                return True
        return False

    def _dep_needs_headers(self, dep: ParamIR) -> bool:
        """Return True if a Depends provider chain requires HeaderMap."""
        provider = self._functions.get(dep.depends_on or "")
        if provider is None:
            return False
        for p in provider.params:
            if p.is_header or p.is_cookie:
                return True
            if p.depends_on is not None and self._dep_needs_headers(p):
                return True
        return False

    def _emit_depends_chain(self, dep: ParamIR, emitted: set[str]) -> list[str]:
        """Emit chained Depends(...) provider invocations in topological order."""
        assert dep.depends_on is not None
        lines: list[str] = []
        provider = self._functions.get(dep.depends_on)
        arg_names: list[str] = []

        if provider is not None:
            for sub_param in provider.params:
                if sub_param.depends_on is not None:
                    sub_var = f"__dep_{sub_param.depends_on}"
                    if sub_var not in emitted:
                        sub_alias = ParamIR(
                            name=sub_var,
                            py_type=sub_param.py_type,
                            depends_on=sub_param.depends_on,
                        )
                        lines.extend(self._emit_depends_chain(sub_alias, emitted))
                    arg_names.append(f"{sub_var}.clone()")
                elif sub_param.is_header:
                    hdr_var = f"__hdr_{sub_param.name}"
                    lines.append(
                        self._emit_header_extract(
                            ParamIR(
                                name=hdr_var,
                                py_type=sub_param.py_type,
                                is_header=True,
                                header_alias=sub_param.header_alias or sub_param.name,
                            )
                        )
                    )
                    arg_names.append(hdr_var)
                elif sub_param.is_cookie:
                    ck_var = f"__ck_{sub_param.name}"
                    lines.append(
                        self._emit_cookie_extract(
                            ParamIR(
                                name=ck_var,
                                py_type=sub_param.py_type,
                                is_cookie=True,
                                cookie_alias=sub_param.cookie_alias or sub_param.name,
                            )
                        )
                    )
                    arg_names.append(ck_var)
                elif (
                    isinstance(sub_param.py_type, PrimitiveType)
                    and sub_param.py_type.kind == PrimitiveKind.DATABASE
                ):
                    arg_names.append("pycast_state.db.clone()")
                elif isinstance(sub_param.py_type, SharedStateType):
                    arg_names.append("pycast_state.shared_state.clone()")

        await_suffix = ".await" if provider is not None and provider.is_async else ""
        args_str = ", ".join(arg_names)
        lines.append(
            f"    let {dep.name}: {self._rust_type(dep.py_type)} = "
            f"{dep.depends_on}({args_str}){await_suffix};"
        )
        emitted.add(dep.name)
        return lines

    def _emit_query_struct(self, struct_name: str, query_params: list[ParamIR]) -> str:
        """Emit a Serde query parameter struct with optional defaults."""
        default_fns: list[str] = []
        field_lines: list[str] = []
        for param in query_params:
            if param.default is not None:
                if (
                    isinstance(param.py_type, OptionalType)
                    and isinstance(param.default, LiteralExpr)
                    and param.default.value is None
                ):
                    field_lines.append("    #[serde(default)]")
                else:
                    fn_name = f"default_{struct_name.lower()}_{param.name}"
                    field_lines.append(f'    #[serde(default = "{fn_name}")]')
                    default_expr = self._emit_typed_expr(param.default, param.py_type)
                    default_fns.append(
                        f"fn {fn_name}() -> {param.py_type.to_rust()} {{\n"
                        f"    {default_expr}\n"
                        f"}}"
                    )
            field_lines.append(f"    pub {param.name}: {param.py_type.to_rust()},")

        struct_def = (
            f"#[derive(Debug, Deserialize)]\n"
            f"struct {struct_name} {{\n"
            f"{chr(10).join(field_lines)}\n"
            f"}}"
        )
        if default_fns:
            return "\n\n".join([struct_def, *default_fns])
        return struct_def

    @staticmethod
    def _route_return_signature(route: RouteIR) -> str:
        """Return the Axum handler Result return signature."""
        ret_type = route.handler.return_type
        if isinstance(ret_type, PrimitiveType) and ret_type.kind == PrimitiveKind.NONE:
            return "Result<StatusCode, AppError>"
        if route.page_size is not None and isinstance(ret_type, ListType):
            elem_ty = ret_type.element.to_rust()
            return f"Result<Json<PaginatedResponse<{elem_ty}>>, AppError>"
        if route.status_code != 200:
            return f"Result<(StatusCode, Json<{ret_type.to_rust()}>), AppError>"
        return f"Result<Json<{ret_type.to_rust()}>, AppError>"

    def _emit_statements(
        self,
        stmts: tuple[StatementIR, ...],
        indent: int,
        route_context: RouteIR | None,
    ) -> str:
        """Emit a sequence of statements at the given indentation level."""
        lines: list[str] = []
        prefix = "    " * indent
        for stmt in stmts:
            lines.append(self._emit_stmt(stmt, indent, prefix, route_context))
        return "\n".join(lines)

    def _emit_stmt(
        self,
        stmt: StatementIR,
        indent: int,
        prefix: str,
        route_context: RouteIR | None,
    ) -> str:
        """Emit a single IR statement as Rust code."""
        if isinstance(stmt, VarDeclStmt):
            mut_kw = "mut " if stmt.mutable else ""
            expr = self._emit_typed_expr(stmt.value, stmt.py_type)
            self._var_types[stmt.name] = stmt.py_type
            return f"{prefix}let {mut_kw}{stmt.name}: {stmt.py_type.to_rust()} = {expr};"

        if isinstance(stmt, AssignStmt):
            target_type = self._var_types.get(stmt.name)
            rendered = (
                self._emit_typed_expr(stmt.value, target_type)
                if target_type is not None
                else self._emit_expr(stmt.value)
            )
            return f"{prefix}{stmt.name} = {rendered};"

        if isinstance(stmt, AugAssignStmt):
            return f"{prefix}{stmt.name} {stmt.operator}= {self._emit_expr(stmt.value)};"

        if isinstance(stmt, ReturnStmt):
            return self._emit_return(stmt, prefix, route_context)

        if isinstance(stmt, RaiseHttpExceptionStmt):
            detail = self._emit_expr(stmt.detail)
            status_expr = (
                f"StatusCode::from_u16({stmt.status_code})"
                ".unwrap_or(StatusCode::INTERNAL_SERVER_ERROR)"
            )
            return f"{prefix}return Err(AppError::new({status_expr}, {detail}));"

        if isinstance(stmt, IfStmt):
            cond = self._emit_expr(stmt.condition)
            then_code = self._emit_statements(stmt.then_body, indent + 1, route_context)
            if not stmt.else_body:
                return f"{prefix}if {cond} {{\n{then_code}\n{prefix}}}"
            else_code = self._emit_statements(stmt.else_body, indent + 1, route_context)
            return f"{prefix}if {cond} {{\n{then_code}\n{prefix}}} else {{\n{else_code}\n{prefix}}}"

        if isinstance(stmt, MatchStmt):
            return self._emit_match(stmt, indent, prefix, route_context)

        if isinstance(stmt, TryExceptStmt):
            try_code = self._emit_statements(stmt.try_body, indent + 2, route_context)
            exc_code = self._emit_statements(stmt.except_body, indent + 2, route_context)
            err_bind = stmt.exception_var or "_err"
            return (
                f"{prefix}let __try_res: Result<(), AppError> = (|| {{\n"
                f"{try_code}\n"
                f"{prefix}    Ok(())\n"
                f"{prefix}}})();\n"
                f"{prefix}if let Err({err_bind}) = __try_res {{\n"
                f"{exc_code}\n"
                f"{prefix}}}"
            )

        if isinstance(stmt, WithStmt):
            body_code = self._emit_statements(stmt.body, indent + 1, route_context)
            if stmt.is_atomic_tx:
                db_var = next(
                    (
                        name
                        for name, ty in self._var_types.items()
                        if isinstance(ty, PrimitiveType) and ty.kind == PrimitiveKind.DATABASE
                    ),
                    "__pycast_db",
                )
                err = (
                    ".map_err(|e| AppError::new("
                    "StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))?"
                )
                return (
                    f"{prefix}{{\n"
                    f"{prefix}    let mut __tx = {db_var}.begin().await{err};\n"
                    f"{body_code}\n"
                    f"{prefix}    __tx.commit().await{err};\n"
                    f"{prefix}}}"
                )
            ctx_code = self._emit_expr(stmt.context_expr)
            bind_line = (
                f"{prefix}    let {stmt.target_var} = {ctx_code};\n"
                if stmt.target_var is not None
                else f"{prefix}    let _ctx = {ctx_code};\n"
            )
            return f"{prefix}{{\n{bind_line}{body_code}\n{prefix}}}"

        if isinstance(stmt, WhileStmt):
            cond = self._emit_expr(stmt.condition)
            body = self._emit_statements(stmt.body, indent + 1, route_context)
            return f"{prefix}while {cond} {{\n{body}\n{prefix}}}"

        if isinstance(stmt, ForRangeStmt):
            start = self._emit_expr(stmt.start)
            stop = self._emit_expr(stmt.stop)
            body = self._emit_statements(stmt.body, indent + 1, route_context)
            return f"{prefix}for {stmt.target} in {start}..{stop} {{\n{body}\n{prefix}}}"

        if isinstance(stmt, ForIterStmt):
            iterable = self._emit_expr(stmt.iterable)
            body = self._emit_statements(stmt.body, indent + 1, route_context)
            return f"{prefix}for {stmt.target} in {iterable} {{\n{body}\n{prefix}}}"

        if isinstance(stmt, ExprStmt):
            return f"{prefix}{self._emit_expr(stmt.expr)};"

        return f"{prefix}();"

    def _emit_match(
        self,
        stmt: MatchStmt,
        indent: int,
        prefix: str,
        route_context: RouteIR | None,
    ) -> str:
        """Emit a Rust match statement supporting string, numeric, enum, and wildcard arms."""
        subject_type = self._infer_expr_type(stmt.subject)
        is_string_match = (
            isinstance(subject_type, PrimitiveType) and subject_type.kind == PrimitiveKind.STR
        )
        subject_code = self._emit_expr(stmt.subject)
        if is_string_match:
            subject_code = f"{subject_code}.as_str()"

        arm_prefix = "    " * (indent + 1)
        arms: list[str] = []
        has_wildcard = False
        for case in stmt.cases:
            if case.pattern is None:
                pat_code = "_"
                has_wildcard = True
            elif isinstance(case.pattern, LiteralExpr) and isinstance(case.pattern.value, str):
                pat_code = _escape_rust_string(case.pattern.value)
            else:
                pat_code = self._emit_expr(case.pattern)
            body_code = self._emit_statements(case.body, indent + 2, route_context)
            arms.append(f"{arm_prefix}{pat_code} => {{\n{body_code}\n{arm_prefix}}}")

        if not has_wildcard:
            arms.append(f"{arm_prefix}_ => {{}}")

        arms_block = "\n".join(arms)
        return f"{prefix}match {subject_code} {{\n{arms_block}\n{prefix}}}"

    def _emit_return(
        self,
        stmt: ReturnStmt,
        prefix: str,
        route_context: RouteIR | None,
    ) -> str:
        """Emit a Rust return statement adapted for plain functions or Axum handlers."""
        if route_context is None:
            if stmt.value is None:
                return f"{prefix}return;"
            return f"{prefix}return {self._emit_expr(stmt.value)};"

        ret_type = route_context.handler.return_type
        if isinstance(ret_type, PrimitiveType) and ret_type.kind == PrimitiveKind.NONE:
            status = route_context.status_code if route_context.status_code != 200 else 204
            return (
                f"{prefix}return Ok(StatusCode::from_u16({status})"
                f".unwrap_or(StatusCode::NO_CONTENT));"
            )

        value_code = (
            self._emit_typed_expr(stmt.value, ret_type)
            if stmt.value is not None
            else "Default::default()"
        )
        if route_context.page_size is not None and isinstance(ret_type, ListType):
            ps = route_context.page_size
            return (
                f"{prefix}let __items = {value_code};\n"
                f"{prefix}let __count = __items.len() as i64;\n"
                f"{prefix}let __page: i64 = __req_query.get(\"page\")"
                ".and_then(|v| v.parse().ok()).unwrap_or(1).max(1);\n"
                f"{prefix}let __start = ((__page - 1) * {ps}) as usize;\n"
                f"{prefix}let __page_items = __items.into_iter().skip(__start)"
                f".take({ps} as usize).collect::<Vec<_>>();\n"
                f"{prefix}return Ok(Json(PaginatedResponse {{\n"
                f"{prefix}    count: __count, page: __page, page_size: {ps}, "
                "results: __page_items,\n"
                f"{prefix}}}));"
            )
        if route_context.status_code != 200:
            return (
                f"{prefix}return Ok(("
                f"StatusCode::from_u16({route_context.status_code}).unwrap_or(StatusCode::OK), "
                f"Json({value_code})));"
            )
        return f"{prefix}return Ok(Json({value_code}));"

    def _infer_expr_type(self, expr: ExprIR) -> PyType | None:
        """Infer the static PyType of a variable or model attribute expression if known."""
        if isinstance(expr, VarExpr):
            return self._var_types.get(expr.name)
        if isinstance(expr, AttributeExpr):
            if isinstance(expr.target, VarExpr) and expr.target.name in self._enums:
                return ModelRefType(name=expr.target.name)
            owner_type = self._infer_expr_type(expr.target)
            if isinstance(owner_type, ModelRefType):
                model = self._models.get(owner_type.name)
                if model is not None:
                    for field in model.fields:
                        if field.name == expr.attribute:
                            return field.py_type
        return None

    def _emit_typed_expr(self, expr: ExprIR, expected_type: PyType) -> str:
        """Emit an expression coerced to match an expected target type."""
        if isinstance(expected_type, UnionType):
            return f"serde_json::json!({self._emit_value_expr(expr)})"

        if isinstance(expected_type, OptionalType):
            if isinstance(expr, LiteralExpr) and expr.value is None:
                return "None"
            inferred = self._infer_expr_type(expr)
            if isinstance(inferred, OptionalType):
                return self._emit_value_expr(expr)
            return f"Some({self._emit_typed_expr(expr, expected_type.inner)})"

        if (
            isinstance(expected_type, PrimitiveType)
            and expected_type.kind == PrimitiveKind.FLOAT
            and isinstance(expr, LiteralExpr)
            and isinstance(expr.value, int)
            and not isinstance(expr.value, bool)
        ):
            return f"{float(expr.value)}"

        return self._emit_value_expr(expr)

    def _emit_value_expr(self, expr: ExprIR) -> str:
        """Emit an expression as an owned value, cloning non-copy bindings to avoid move errors."""
        rendered = self._emit_expr(expr)
        if (
            isinstance(expr, AttributeExpr)
            and isinstance(expr.target, VarExpr)
            and expr.target.name in self._enums
        ):
            return rendered
        if isinstance(expr, (VarExpr, AttributeExpr)):
            inferred = self._infer_expr_type(expr)
            if isinstance(inferred, PrimitiveType) and inferred.kind in {
                PrimitiveKind.INT,
                PrimitiveKind.FLOAT,
                PrimitiveKind.BOOL,
            }:
                return rendered
            return f"{rendered}.clone()"
        return rendered

    def _emit_expr(self, expr: ExprIR) -> str:
        """Emit an IR expression as Rust code."""
        if isinstance(expr, LiteralExpr):
            if expr.value is None:
                return "None"
            if isinstance(expr.value, bool):
                return "true" if expr.value else "false"
            if isinstance(expr.value, str):
                return f"{_escape_rust_string(expr.value)}.to_string()"
            return str(expr.value)

        if isinstance(expr, VarExpr):
            return expr.name

        if isinstance(expr, BinaryExpr):
            left = self._emit_expr(expr.left)
            if expr.operator == "is_none":
                return f"{left}.is_none()"
            if expr.operator == "is_some":
                return f"{left}.is_some()"
            right = self._emit_expr(expr.right)
            if expr.operator == "in":
                right_type = self._infer_expr_type(expr.right)
                if isinstance(right_type, DictType):
                    return f"{right}.contains_key(&{left})"
                return f"{right}.contains(&{left})"
            if expr.operator == "not_in":
                right_type = self._infer_expr_type(expr.right)
                if isinstance(right_type, DictType):
                    return f"!{right}.contains_key(&{left})"
                return f"!{right}.contains(&{left})"
            operator = "/" if expr.operator == "//" else expr.operator
            return f"({left} {operator} {right})"

        if isinstance(expr, UnaryExpr):
            return f"({expr.operator}{self._emit_expr(expr.operand)})"

        if isinstance(expr, AttributeExpr):
            if isinstance(expr.target, VarExpr) and expr.target.name in self._enums:
                return f"{expr.target.name}::{expr.attribute}"
            return f"{self._emit_expr(expr.target)}.{expr.attribute}"

        if isinstance(expr, IndexExpr):
            target = self._emit_expr(expr.target)
            idx = self._emit_expr(expr.index)
            target_type = self._infer_expr_type(expr.target)
            if isinstance(target_type, DictType):
                return f"{target}.get(&{idx}).cloned().unwrap_or_default()"
            return f"{target}[({idx}) as usize].clone()"

        if isinstance(expr, SliceExpr):
            target = self._emit_expr(expr.target)
            start = f"({self._emit_expr(expr.start)}) as usize" if expr.start is not None else "0"
            stop = (
                f"({self._emit_expr(expr.stop)}) as usize"
                if expr.stop is not None
                else f"{target}.len()"
            )
            target_type = self._infer_expr_type(expr.target)
            if isinstance(target_type, PrimitiveType) and target_type.kind == PrimitiveKind.STR:
                return (
                    f"{target}.chars().skip({start})"
                    f".take(({stop}).saturating_sub({start})).collect::<String>()"
                )
            return f"{target}[{start}..{stop}].to_vec()"

        if isinstance(expr, ListLiteralExpr):
            elements = ", ".join(self._emit_value_expr(el) for el in expr.elements)
            return f"vec![{elements}]"

        if isinstance(expr, DictLiteralExpr):
            if not expr.entries:
                return "HashMap::new()"
            pairs = ", ".join(
                f"({self._emit_value_expr(k)}, {self._emit_value_expr(v)})"
                for k, v in expr.entries
            )
            return f"HashMap::from([{pairs}])"

        if isinstance(expr, ListCompExpr):
            iterable = self._emit_value_expr(expr.iterable)
            elt = self._emit_expr(expr.element)
            if expr.condition is not None:
                cond = self._emit_expr(expr.condition)
                t = expr.target
                return (
                    f"{iterable}.into_iter()"
                    f".filter(|{t}| {{ let {t} = {t}.clone(); {cond} }})"
                    f".map(|{t}| {elt}).collect::<Vec<_>>()"
                )
            return f"{iterable}.into_iter().map(|{expr.target}| {elt}).collect::<Vec<_>>()"

        if isinstance(expr, DictCompExpr):
            iterable = self._emit_value_expr(expr.iterable)
            key_code = self._emit_expr(expr.key)
            val_code = self._emit_expr(expr.value)
            if expr.condition is not None:
                cond = self._emit_expr(expr.condition)
                t = expr.target
                return (
                    f"{iterable}.into_iter()"
                    f".filter(|{t}| {{ let {t} = {t}.clone(); {cond} }})"
                    f".map(|{t}| ({key_code}, {val_code})).collect::<HashMap<_, _>>()"
                )
            return (
                f"{iterable}.into_iter()"
                f".map(|{expr.target}| ({key_code}, {val_code})).collect::<HashMap<_, _>>()"
            )

        if isinstance(expr, SetCompExpr):
            iterable = self._emit_value_expr(expr.iterable)
            elt = self._emit_expr(expr.element)
            if expr.condition is not None:
                cond = self._emit_expr(expr.condition)
                t = expr.target
                return (
                    f"{iterable}.into_iter()"
                    f".filter(|{t}| {{ let {t} = {t}.clone(); {cond} }})"
                    f".map(|{t}| {elt}).collect::<std::collections::HashSet<_>>()"
                )
            return (
                f"{iterable}.into_iter()"
                f".map(|{expr.target}| {elt}).collect::<std::collections::HashSet<_>>()"
            )

        if isinstance(expr, GeneratorExpr):
            iterable = self._emit_value_expr(expr.iterable)
            elt = self._emit_expr(expr.element)
            if expr.condition is not None:
                cond = self._emit_expr(expr.condition)
                t = expr.target
                return (
                    f"{iterable}.into_iter()"
                    f".filter(|{t}| {{ let {t} = {t}.clone(); {cond} }})"
                    f".map(|{t}| {elt}).collect::<Vec<_>>()"
                )
            return f"{iterable}.into_iter().map(|{expr.target}| {elt}).collect::<Vec<_>>()"

        if isinstance(expr, LambdaExpr):
            params = ", ".join(expr.params)
            return f"|{params}| {self._emit_expr(expr.body)}"

        if isinstance(expr, FStringExpr):
            template = _escape_rust_string(expr.template)
            if not expr.args:
                return f"{template}.to_string()"
            args = ", ".join(self._emit_expr(arg) for arg in expr.args)
            return f"format!({template}, {args})"

        if isinstance(expr, DjangoQuerySetExpr):
            return self._emit_django_queryset(expr)

        if isinstance(expr, MethodCallExpr):
            return self._emit_method_call(expr)

        if isinstance(expr, CallExpr):
            return self._emit_call(expr)

        return "()"

    def _emit_django_queryset(self, qs: DjangoQuerySetExpr) -> str:
        """Translate Django ORM QuerySet (Q, F, Subquery, OuterRef, annotate, lookups) to SQLx."""
        sql_str, binds = self._build_django_sql(qs, outer_table=None, param_start=1)
        binds_code = "".join(binds)
        err_map = ".map_err(|e| AppError::new(StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))?"
        db_var = next(
            (
                name
                for name, ty in self._var_types.items()
                if isinstance(ty, PrimitiveType) and ty.kind == PrimitiveKind.DATABASE
            ),
            "__pycast_db",
        )
        escaped_sql = _escape_rust_string(sql_str)
        if qs.operation in {"count", "aggregate"}:
            return (
                f"sqlx::query_scalar::<_, i64>({escaped_sql}){binds_code}"
                f".fetch_one(&{db_var}).await{err_map}"
            )
        if qs.operation == "exists":
            return (
                f"sqlx::query_scalar::<_, bool>({escaped_sql}){binds_code}"
                f".fetch_one(&{db_var}).await{err_map}"
            )
        if qs.operation in {"delete", "update"}:
            return (
                f"sqlx::query({escaped_sql}){binds_code}"
                f".execute(&{db_var}).await"
                f".map(|r| r.rows_affected() as i64){err_map}"
            )
        if qs.operation == "first":
            return (
                f"sqlx::query_as::<_, {qs.model_name}>({escaped_sql}){binds_code}"
                f".fetch_optional(&{db_var}).await{err_map}"
            )
        if qs.operation in {"get", "create", "update_or_create"}:
            return (
                f"sqlx::query_as::<_, {qs.model_name}>({escaped_sql}){binds_code}"
                f".fetch_one(&{db_var}).await{err_map}"
            )
        return (
            f"sqlx::query_as::<_, {qs.model_name}>({escaped_sql}){binds_code}"
            f".fetch_all(&{db_var}).await{err_map}"
        )

    def _build_django_sql(
        self,
        qs: DjangoQuerySetExpr,
        outer_table: str | None,
        param_start: int,
    ) -> tuple[str, list[str]]:
        """Compile a DjangoQuerySetExpr into a parameterized SQL string and .bind() list."""
        model = self._models.get(qs.model_name)
        table = (
            model.db_table
            if model is not None and model.db_table is not None
            else f"{qs.model_name.lower()}s"
        )
        param_idx = [param_start]
        binds: list[str] = []

        def render_leaf(col: str, lookup: str, val_expr: ExprIR | None) -> str:
            if lookup == "isnull" and isinstance(val_expr, LiteralExpr):
                return f"{col} IS NULL" if val_expr.value else f"{col} IS NOT NULL"
            if isinstance(val_expr, OrmColumnRefExpr):
                rhs = (
                    f"{outer_table}.{val_expr.column}"
                    if (val_expr.is_outer_ref and outer_table)
                    else val_expr.column
                )
                op = self._lookup_sql_op(lookup)
                return f"{col} {op} {rhs}"
            if isinstance(val_expr, OrmSubqueryExpr):
                sub_sql, sub_binds = self._build_django_sql(
                    val_expr.queryset, outer_table=table, param_start=param_idx[0]
                )
                param_idx[0] += len(sub_binds)
                binds.extend(sub_binds)
                op = self._lookup_sql_op(lookup)
                return f"{col} {op} ({sub_sql} LIMIT 1)"
            idx = param_idx[0]
            param_idx[0] += 1
            if val_expr is not None:
                binds.append(f".bind({self._emit_value_expr(val_expr)})")
            if lookup == "icontains":
                return f"LOWER({col}) LIKE LOWER(${idx})"
            if lookup == "contains":
                return f"{col} LIKE ${idx}"
            op = self._lookup_sql_op(lookup)
            return f"{col} {op} ${idx}"

        def render_q(node: OrmFilterExpr) -> str:
            if node.kind == "not":
                return f"(NOT {render_q(node.children[0])})"
            if node.kind == "and":
                return f"({' AND '.join(render_q(c) for c in node.children)})"
            if node.kind == "or":
                return f"({' OR '.join(render_q(c) for c in node.children)})"
            return render_leaf(node.field, node.lookup, node.value)

        where_parts: list[str] = [render_q(q) for q in qs.q_filters]
        known_lookups = {"exact", "gt", "gte", "lt", "lte", "icontains", "contains", "isnull"}
        for raw_key, val_expr in qs.filters:
            if "__" in raw_key and raw_key.rsplit("__", 1)[1] in known_lookups:
                col, lookup = raw_key.rsplit("__", 1)
            else:
                col, lookup = raw_key, "exact"
            where_parts.append(render_leaf(col, lookup, val_expr))
        for raw_key, val_expr in qs.excludes:
            if "__" in raw_key and raw_key.rsplit("__", 1)[1] in known_lookups:
                col, lookup = raw_key.rsplit("__", 1)
            else:
                col, lookup = raw_key, "exact"
            where_parts.append(f"NOT ({render_leaf(col, lookup, val_expr)})")

        where_sql = f" WHERE {' AND '.join(where_parts)}" if where_parts else ""
        order_parts = [
            f"{f[1:]} DESC" if f.startswith("-") else f"{f} ASC" for f in qs.order_by
        ]
        order_sql = f" ORDER BY {', '.join(order_parts)}" if order_parts else ""
        for_update_sql = " FOR UPDATE" if qs.select_for_update else ""
        distinct_sql = "DISTINCT " if qs.distinct else ""
        cols_sql = ", ".join(qs.selected_fields) if qs.selected_fields else "*"

        if qs.operation == "create":
            cols = ", ".join(c for c, _ in qs.update_fields)
            placeholders: list[str] = []
            for _, val_expr in qs.update_fields:
                idx = param_idx[0]
                param_idx[0] += 1
                placeholders.append(f"${idx}")
                binds.append(f".bind({self._emit_value_expr(val_expr)})")
            vals = ", ".join(placeholders)
            return f"INSERT INTO {table} ({cols}) VALUES ({vals}) RETURNING *", binds

        if qs.operation == "update_or_create":
            cols = ", ".join(c for c, _ in qs.update_fields)
            placeholders = []
            updates: list[str] = []
            for col_name, val_expr in qs.update_fields:
                idx = param_idx[0]
                param_idx[0] += 1
                placeholders.append(f"${idx}")
                binds.append(f".bind({self._emit_value_expr(val_expr)})")
                if col_name != "id":
                    updates.append(f"{col_name} = EXCLUDED.{col_name}")
            vals = ", ".join(placeholders)
            upd_clause = ", ".join(updates) if updates else "id = EXCLUDED.id"
            return (
                f"INSERT INTO {table} ({cols}) VALUES ({vals}) "
                f"ON CONFLICT (id) DO UPDATE SET {upd_clause} RETURNING *"
            ), binds

        if qs.operation == "update":
            set_binds: list[str] = []
            set_parts: list[str] = []
            param_idx[0] = param_start
            for col_name, val_expr in qs.update_fields:
                idx = param_idx[0]
                param_idx[0] += 1
                set_parts.append(f"{col_name} = ${idx}")
                set_binds.append(f".bind({self._emit_value_expr(val_expr)})")
            binds.clear()
            binds.extend(set_binds)
            upd_where_parts: list[str] = [render_q(q) for q in qs.q_filters]
            for raw_key, val_expr in qs.filters:
                if "__" in raw_key and raw_key.rsplit("__", 1)[1] in known_lookups:
                    col, lookup = raw_key.rsplit("__", 1)
                else:
                    col, lookup = raw_key, "exact"
                upd_where_parts.append(render_leaf(col, lookup, val_expr))
            upd_where_sql = f" WHERE {' AND '.join(upd_where_parts)}" if upd_where_parts else ""
            return f"UPDATE {table} SET {', '.join(set_parts)}{upd_where_sql}", binds

        if qs.operation == "delete":
            return f"DELETE FROM {table}{where_sql}", binds

        if qs.operation == "exists":
            return f"SELECT EXISTS(SELECT 1 FROM {table}{where_sql})", binds

        if qs.operation == "count":
            return f"SELECT COUNT(*) FROM {table}{where_sql}", binds

        if qs.operation == "aggregate" and qs.annotations:
            ann = qs.annotations[0]
            return f"SELECT {ann.func}({ann.field}) FROM {table}{where_sql}", binds

        if qs.operation == "first":
            return (
                f"SELECT {distinct_sql}{cols_sql} FROM {table}"
                f"{where_sql}{order_sql} LIMIT 1{for_update_sql}"
            ), binds

        if qs.annotations:
            ann_cols = ", ".join(f"{a.func}({a.field}) AS {a.alias}" for a in qs.annotations)
            return (
                f"SELECT {distinct_sql}{cols_sql}, {ann_cols} FROM {table}"
                f"{where_sql} GROUP BY id{order_sql}{for_update_sql}",
                binds,
            )
        return (
            f"SELECT {distinct_sql}{cols_sql} FROM {table}{where_sql}{order_sql}{for_update_sql}",
            binds,
        )

    @staticmethod
    def _lookup_sql_op(lookup: str) -> str:
        """Map Django lookup name to SQL comparison operator."""
        return {
            "exact": "=",
            "gt": ">",
            "gte": ">=",
            "lt": "<",
            "lte": "<=",
        }.get(lookup, "=")

    def _emit_method_call(self, call: MethodCallExpr) -> str:
        """Translate common Python str, list, dict, Database, and SharedState methods to Rust."""
        receiver = self._emit_expr(call.receiver)
        receiver_type = self._infer_expr_type(call.receiver)
        args = [self._emit_value_expr(arg) for arg in call.args]

        ext_type_name = receiver_type.name if isinstance(receiver_type, ExternalType) else None
        plugin_method = self._plugins.map_method_call(
            receiver,
            ext_type_name,
            call.method,
            args,
            self._active_plugins,
        )
        if plugin_method is not None:
            return plugin_method

        if isinstance(receiver_type, SharedStateType):
            if call.method == "get":
                return f"{receiver}.read().await.clone()"
            if call.method == "set" and len(args) == 1:
                return f"*{receiver}.write().await = {args[0]}"

        if (
            isinstance(receiver_type, PrimitiveType)
            and receiver_type.kind == PrimitiveKind.BACKGROUND_TASKS
            and call.method == "add_task"
            and call.args
            and isinstance(call.args[0], VarExpr)
        ):
            task_fn = call.args[0].name
            task_args = ", ".join(self._emit_value_expr(a) for a in call.args[1:])
            fn_ir = self._functions.get(task_fn)
            await_kw = ".await" if fn_ir is not None and fn_ir.is_async else ""
            return f"tokio::spawn(async move {{ let _ = {task_fn}({task_args}){await_kw}; }})"

        if (
            isinstance(receiver_type, PrimitiveType)
            and receiver_type.kind == PrimitiveKind.DATABASE
        ):
            return self._emit_database_call(receiver, call.method, call.args)

        if call.method == "upper" and not args:
            return f"{receiver}.to_uppercase()"
        if call.method == "lower" and not args:
            return f"{receiver}.to_lowercase()"
        if call.method == "strip" and not args:
            return f"{receiver}.trim().to_string()"
        if call.method == "startswith" and len(args) == 1:
            return f"{receiver}.starts_with(&{args[0]})"
        if call.method == "endswith" and len(args) == 1:
            return f"{receiver}.ends_with(&{args[0]})"
        if call.method == "replace" and len(args) == 2:
            return f"{receiver}.replace(&{args[0]}, &{args[1]})"
        if call.method == "split" and len(args) == 1:
            return (
                f"{receiver}.split(&{args[0]})"
                ".map(|s| s.to_string()).collect::<Vec<String>>()"
            )
        if call.method == "append" and len(args) == 1:
            return f"{receiver}.push({args[0]})"
        if call.method == "get" and len(args) == 2:
            return f"{receiver}.get(&{args[0]}).cloned().unwrap_or({args[1]})"

        return f"{receiver}.{call.method}({', '.join(args)})"

    def _emit_database_call(self, receiver: str, method: str, raw_args: tuple[ExprIR, ...]) -> str:
        """Emit parameterized SQLx query calls using .bind(...) to prevent SQL injection."""
        err_map = ".map_err(|e| AppError::new(StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))?"

        def build_binds(param_expr: ExprIR | None) -> str:
            if param_expr is None:
                return ""
            if isinstance(param_expr, ListLiteralExpr):
                return "".join(f".bind({self._emit_value_expr(el)})" for el in param_expr.elements)
            return f".bind({self._emit_value_expr(param_expr)})"

        if method == "execute" and raw_args:
            query = self._emit_value_expr(raw_args[0])
            binds = build_binds(raw_args[1] if len(raw_args) > 1 else None)
            return (
                f"sqlx::query(&{query}){binds}.execute(&{receiver}).await"
                f".map(|r| r.rows_affected() as i64){err_map}"
            )

        if method == "fetch_scalar_int" and raw_args:
            query = self._emit_value_expr(raw_args[0])
            binds = build_binds(raw_args[1] if len(raw_args) > 1 else None)
            return (
                f"sqlx::query_scalar::<_, i64>(&{query}){binds}"
                f".fetch_one(&{receiver}).await{err_map}"
            )

        if method == "fetch_scalar_str" and raw_args:
            query = self._emit_value_expr(raw_args[0])
            binds = build_binds(raw_args[1] if len(raw_args) > 1 else None)
            return (
                f"sqlx::query_scalar::<_, String>(&{query}){binds}"
                f".fetch_one(&{receiver}).await{err_map}"
            )

        if method == "fetch_one_as" and len(raw_args) >= 2 and isinstance(raw_args[0], VarExpr):
            model_name = raw_args[0].name
            query = self._emit_value_expr(raw_args[1])
            binds = build_binds(raw_args[2] if len(raw_args) > 2 else None)
            return (
                f"sqlx::query_as::<_, {model_name}>(&{query}){binds}"
                f".fetch_one(&{receiver}).await{err_map}"
            )

        if method == "fetch_all_as" and len(raw_args) >= 2 and isinstance(raw_args[0], VarExpr):
            model_name = raw_args[0].name
            query = self._emit_value_expr(raw_args[1])
            binds = build_binds(raw_args[2] if len(raw_args) > 2 else None)
            return (
                f"sqlx::query_as::<_, {model_name}>(&{query}){binds}"
                f".fetch_all(&{receiver}).await{err_map}"
            )

        rendered = ", ".join(self._emit_value_expr(a) for a in raw_args)
        return f"{receiver}.{method}({rendered})"

    def _emit_call(self, call: CallExpr) -> str:
        """Emit builtin, httpx, JWT, model constructor, or function call expressions."""
        if call.callee == "len" and len(call.positional_args) == 1:
            return f"({self._emit_expr(call.positional_args[0])}.len() as i64)"

        if call.callee == "sum" and len(call.positional_args) == 1:
            return f"{self._emit_expr(call.positional_args[0])}.iter().copied().sum::<i64>()"

        if call.callee == "min" and len(call.positional_args) == 1:
            target = self._emit_expr(call.positional_args[0])
            return f"{target}.iter().copied().min().unwrap_or_default()"

        if call.callee == "max" and len(call.positional_args) == 1:
            target = self._emit_expr(call.positional_args[0])
            return f"{target}.iter().copied().max().unwrap_or_default()"

        if call.callee == "sorted" and len(call.positional_args) == 1:
            arg = self._emit_value_expr(call.positional_args[0])
            return f"{{ let mut __s = {arg}; __s.sort(); __s }}"

        if call.callee == "timezone.now" and not call.positional_args:
            return "chrono::Utc::now()"

        if call.callee in {"HttpResponse", "JsonResponse"} and call.positional_args:
            return self._emit_value_expr(call.positional_args[0])

        if call.callee == "verify_jwt" and len(call.positional_args) == 2:
            tok = self._emit_value_expr(call.positional_args[0])
            sec = self._emit_value_expr(call.positional_args[1])
            return f"pycast_verify_jwt({tok}, {sec})?"

        if call.callee == "httpx.get" and len(call.positional_args) == 1:
            url = self._emit_value_expr(call.positional_args[0])
            return (
                f"reqwest::get({url}).await"
                ".map_err(|e| AppError::new(StatusCode::BAD_GATEWAY, e.to_string()))?"
                ".text().await"
                ".map_err(|e| AppError::new(StatusCode::BAD_GATEWAY, e.to_string()))?"
            )

        if call.callee in self._models:
            model = self._models[call.callee]
            if model.is_settings and not call.positional_args and not call.keyword_args:
                return f"{model.name}::from_env()"
            return self._emit_model_constructor(model, call)

        args = [self._emit_value_expr(arg) for arg in call.positional_args]
        args.extend(self._emit_value_expr(val) for _, val in call.keyword_args)
        plugin_call = self._plugins.map_call(call.callee, args, self._active_plugins)
        if plugin_call is not None:
            return plugin_call
        return f"{call.callee}({', '.join(args)})"

    def _emit_model_constructor(self, model: ModelIR, call: CallExpr) -> str:
        """Emit Rust struct literal instantiation for a Pydantic BaseModel."""
        provided: dict[str, ExprIR] = {}
        for index, arg in enumerate(call.positional_args):
            if index < len(model.fields):
                provided[model.fields[index].name] = arg
        for key, val in call.keyword_args:
            provided[key] = val

        field_inits: list[str] = []
        for field in model.fields:
            if field.name in provided:
                rendered = self._emit_typed_expr(provided[field.name], field.py_type)
            elif field.default is not None:
                rendered = self._emit_typed_expr(field.default, field.py_type)
            else:
                rendered = "Default::default()"
            field_inits.append(f"{field.name}: {rendered}")

        return f"{model.name} {{ {', '.join(field_inits)} }}"

    @staticmethod
    def _emit_cors_layer(cors: CorsConfig) -> str:
        """Emit strict or permissive tower-http CorsLayer from CorsConfig."""
        if cors.allow_origins == ("*",):
            origin_expr = ".allow_origin(Any)"
        else:
            vals = ", ".join(
                f"HeaderValue::from_static({_escape_rust_string(o)})" for o in cors.allow_origins
            )
            origin_expr = f".allow_origin([{vals}])"

        if cors.allow_methods == ("*",):
            method_expr = ".allow_methods(Any)"
        else:
            methods = ", ".join(f"Method::{m.upper()}" for m in cors.allow_methods)
            method_expr = f".allow_methods([{methods}])"

        if cors.allow_headers == ("*",):
            header_expr = ".allow_headers(Any)"
        else:
            headers = ", ".join(
                f"HeaderName::from_static({_escape_rust_string(h.lower())})"
                for h in cors.allow_headers
            )
            header_expr = f".allow_headers([{headers}])"

        return (
            "\n        .layer(\n"
            "            CorsLayer::new()\n"
            f"                {origin_expr}\n"
            f"                {method_expr}\n"
            f"                {header_expr},\n"
            "        )"
        )

    def _emit_main_fn(self, shared_state_inner: PyType | None) -> str:
        """Emit Tokio async main launching Axum server with optional State and CORS."""
        if not self._module.routes:
            return "fn main() {}\n"

        state_init_lines: list[str] = []
        state_layer = ""
        if (
            self._module.uses_database
            or shared_state_inner is not None
            or self._module.uses_throttle
        ):
            init_fields: list[str] = []
            if self._module.uses_database:
                default_url = (
                    "postgres://postgres:postgres@localhost/app"
                    if self._db_backend == "postgres"
                    else "sqlite::memory:"
                )
                pool_type = self._pool_rust_type()
                state_init_lines.append(
                    '    let db_url = std::env::var("DATABASE_URL")'
                    f'.unwrap_or_else(|_| "{default_url}".to_string());\n'
                    f"    let db = {pool_type}::connect(&db_url)\n"
                    '        .await\n        .expect("failed to connect database");'
                )
                init_fields.append("db")
            if shared_state_inner is not None:
                state_init_lines.append(
                    "    let shared_state = std::sync::Arc::new("
                    f"tokio::sync::RwLock::new({shared_state_inner.to_rust()}::default()));"
                )
                init_fields.append("shared_state")
            if self._module.uses_throttle:
                state_init_lines.append(
                    "    let throttle = std::sync::Arc::new("
                    "std::sync::Mutex::new(HashMap::new()));"
                )
                init_fields.append("throttle")
            state_init_lines.append(
                f"    let pycast_state = PyCastAppState {{ {', '.join(init_fields)} }};"
            )
            state_layer = "\n        .with_state(pycast_state)"

        grouped_routes: dict[str, list[RouteIR]] = {}
        for route in self._module.routes:
            axum_path = _axum_route_path(route.path)
            grouped_routes.setdefault(axum_path, []).append(route)

        route_registrations: list[str] = []
        for axum_path, path_routes in grouped_routes.items():
            escaped_path = _escape_rust_string(axum_path)
            first = path_routes[0]
            chain = f"{first.method.value}({first.handler.name})"
            for extra in path_routes[1:]:
                chain += f".{extra.method.value}({extra.handler.name})"
            route_registrations.append(f"        .route({escaped_path}, {chain})")

        routes_block = "\n".join(route_registrations)
        cors_layer = self._emit_cors_layer(self._module.cors) if self._module.cors else ""
        state_setup = ("\n".join(state_init_lines) + "\n\n") if state_init_lines else ""

        return (
            "#[tokio::main]\n"
            "async fn main() {\n"
            f"{state_setup}"
            "    let app = Router::new()\n"
            f"{routes_block}{cors_layer}{state_layer};\n\n"
            "    let port = std::env::var(\"PORT\").unwrap_or_else(|_| \"8000\".to_string());\n"
            "    let addr = format!(\"0.0.0.0:{}\", port);\n"
            "    let listener = tokio::net::TcpListener::bind(&addr)\n"
            "        .await\n"
            "        .expect(\"failed to bind TCP listener\");\n"
            "    axum::serve(listener, app)\n"
            "        .await\n"
            "        .expect(\"server error\");\n"
            "}"
        )
