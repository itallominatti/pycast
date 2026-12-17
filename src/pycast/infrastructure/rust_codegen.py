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
    DictLiteralExpr,
    EnumIR,
    ExprIR,
    ExprStmt,
    FieldIR,
    ForIterStmt,
    ForRangeStmt,
    FStringExpr,
    FunctionIR,
    IfStmt,
    IndexExpr,
    ListCompExpr,
    ListLiteralExpr,
    LiteralExpr,
    MatchStmt,
    MethodCallExpr,
    ModelIR,
    ModuleIR,
    ParamIR,
    RaiseHttpExceptionStmt,
    ReturnStmt,
    RouteIR,
    SliceExpr,
    StatementIR,
    SubModuleIR,
    UnaryExpr,
    VarDeclStmt,
    VarExpr,
    WhileStmt,
)
from pycast.domain.types import (
    DictType,
    ListType,
    ModelRefType,
    OptionalType,
    PrimitiveKind,
    PrimitiveType,
    PyType,
    SharedStateType,
    UnionType,
)
from pycast.infrastructure.project_emitter import CargoFeatures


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

    def __init__(self, module: ModuleIR) -> None:
        """Initialize generator with module metadata and symbol lookup tables."""
        self._module = module
        self._models: dict[str, ModelIR] = {model.name: model for model in module.models}
        self._enums: dict[str, EnumIR] = {enum.name: enum for enum in module.enums}
        self._functions: dict[str, FunctionIR] = {func.name: func for func in module.functions}
        self._var_types: dict[str, PyType] = {}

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

        return CargoFeatures(
            has_routes=bool(self._module.routes),
            has_cors=self._module.cors is not None,
            has_uuid=PrimitiveKind.UUID in kinds,
            has_datetime=PrimitiveKind.DATETIME in kinds,
            has_decimal=PrimitiveKind.DECIMAL in kinds,
            has_regex=has_regex,
            has_httpx=self._module.uses_httpx,
            has_database=self._module.uses_database or PrimitiveKind.DATABASE in kinds,
        )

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
                mod_lines.append(f"pub use {sub.name}::*;")
            sections.append("\n".join(mod_lines))

        if self._module.routes:
            sections.append(self._emit_app_error())

        shared_state_type = self._find_shared_state_inner()
        if self._module.uses_database or shared_state_type is not None:
            sections.append(self._emit_app_state(shared_state_type))

        for enum in self._module.enums:
            if enum.source_module is None:
                sections.append(self._emit_enum(enum))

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
        if self._module.models or self._module.enums or self._module.routes:
            lines.append("use serde::{Deserialize, Serialize};")
        lines.append("use std::collections::HashMap;")
        return "\n".join(lines)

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

    def _emit_app_state(self, shared_state_inner: PyType | None) -> str:
        """Emit Axum application state holding Database pool and/or SharedState."""
        fields: list[str] = []
        if self._module.uses_database:
            fields.append("    pub db: sqlx::SqlitePool,")
        if shared_state_inner is not None:
            rust_inner = shared_state_inner.to_rust()
            state_ty = f"std::sync::Arc<tokio::sync::RwLock<{rust_inner}>>"
            fields.append(f"    pub shared_state: {state_ty},")
        body = "\n".join(fields)
        return f"#[derive(Clone)]\npub struct PyCastAppState {{\n{body}\n}}"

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
        parts.append(
            f"#[derive(Debug, Clone, Default, Serialize, Deserialize)]\n"
            f"pub struct {model.name} {{\n"
            f"{struct_body}\n"
            f"}}"
        )

        if default_fns:
            parts.extend(default_fns)

        if model.is_settings:
            parts.append(self._emit_settings_from_env(model))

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

    def _emit_model_validation(self, model: ModelIR) -> str:
        """Emit Rust runtime validation mirroring Pydantic Field constraints."""
        checks: list[str] = []
        for field in model.fields:
            checks.extend(self._emit_field_checks(field))

        if not checks:
            return (
                f"impl {model.name} {{\n"
                f"    pub fn validate(&self) -> Result<(), AppError> {{\n"
                f"        Ok(())\n"
                f"    }}\n"
                f"}}"
            )

        body = "\n".join(checks)
        return (
            f"impl {model.name} {{\n"
            f"    pub fn validate(&self) -> Result<(), AppError> {{\n"
            f"{body}\n"
            f"        Ok(())\n"
            f"    }}\n"
            f"}}"
        )

    def _emit_field_checks(self, field: FieldIR) -> list[str]:
        """Generate validation checks for a single model field."""
        checks: list[str] = []
        target_type = field.py_type
        is_optional = isinstance(target_type, OptionalType)
        inner_type = target_type.inner if isinstance(target_type, OptionalType) else target_type
        accessor = "value" if is_optional else f"self.{field.name}"
        indent = "            " if is_optional else "        "

        inner_checks: list[str] = []
        if isinstance(inner_type, ModelRefType) and inner_type.name in self._models:
            inner_checks.append(f"{indent}{accessor}.validate()?;")

        constraints = field.constraints
        err_prefix = f"{indent}    return Err(AppError::new(StatusCode::UNPROCESSABLE_ENTITY, "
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
        params = ", ".join(f"{param.name}: {param.py_type.to_rust()}" for param in func.params)
        ret = func.return_type.to_rust()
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
        depends_params: list[ParamIR] = []
        db_param: ParamIR | None = None
        state_param: ParamIR | None = None

        for param in handler.params:
            if param.depends_on is not None:
                depends_params.append(param)
            elif param.is_header:
                header_params.append(param)
            elif isinstance(param.py_type, SharedStateType):
                state_param = param
            elif (
                isinstance(param.py_type, PrimitiveType)
                and param.py_type.kind == PrimitiveKind.DATABASE
            ):
                db_param = param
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

        if (self._module.uses_database or shared_state_inner is not None) and (
            db_param is not None or state_param is not None
        ):
            extractors.append("State(pycast_state): State<PyCastAppState>")
            if db_param is not None:
                prelude_lines.append(f"    let {db_param.name} = pycast_state.db.clone();")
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

        if header_params:
            extractors.append("headers: HeaderMap")
            for param in header_params:
                header_key = (param.header_alias or param.name.replace("_", "-")).lower()
                escaped_key = _escape_rust_string(header_key)
                if isinstance(param.py_type, OptionalType):
                    prelude_lines.append(
                        f"    let {param.name}: Option<String> = headers.get({escaped_key})"
                        ".and_then(|v| v.to_str().ok()).map(|s| s.to_string());"
                    )
                else:
                    missing_msg = _escape_rust_string(f"Missing required header '{header_key}'")
                    prelude_lines.append(
                        f"    let {param.name}: String = headers.get({escaped_key})"
                        ".and_then(|v| v.to_str().ok()).map(|s| s.to_string())"
                        f".ok_or_else(|| AppError::new(StatusCode::BAD_REQUEST, {missing_msg}))?;"
                    )

        if query_params:
            query_struct_name = f"{_to_pascal_case(handler.name)}Query"
            sections.append(self._emit_query_struct(query_struct_name, query_params))
            extractors.append(f"Query(query): Query<{query_struct_name}>")
            for param in query_params:
                prelude_lines.append(f"    let {param.name} = query.{param.name};")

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

        await_suffix = ".await" if provider is not None and provider.is_async else ""
        args_str = ", ".join(arg_names)
        lines.append(
            f"    let {dep.name}: {dep.py_type.to_rust()} = "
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

        if isinstance(expr, FStringExpr):
            template = _escape_rust_string(expr.template)
            if not expr.args:
                return f"{template}.to_string()"
            args = ", ".join(self._emit_expr(arg) for arg in expr.args)
            return f"format!({template}, {args})"

        if isinstance(expr, MethodCallExpr):
            return self._emit_method_call(expr)

        if isinstance(expr, CallExpr):
            return self._emit_call(expr)

        return "()"

    def _emit_method_call(self, call: MethodCallExpr) -> str:
        """Translate common Python str, list, dict, Database, and SharedState methods to Rust."""
        receiver = self._emit_expr(call.receiver)
        receiver_type = self._infer_expr_type(call.receiver)
        args = [self._emit_value_expr(arg) for arg in call.args]

        if isinstance(receiver_type, SharedStateType):
            if call.method == "get":
                return f"{receiver}.read().await.clone()"
            if call.method == "set" and len(args) == 1:
                return f"*{receiver}.write().await = {args[0]}"

        if (
            isinstance(receiver_type, PrimitiveType)
            and receiver_type.kind == PrimitiveKind.DATABASE
        ):
            if call.method == "execute" and len(args) == 1:
                return (
                    f"sqlx::query(&{args[0]}).execute(&{receiver}).await"
                    ".map(|r| r.rows_affected() as i64)"
                    ".map_err(|e| AppError::new(StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))?"
                )
            if call.method == "fetch_scalar_int" and len(args) == 1:
                return (
                    f"sqlx::query_scalar::<_, i64>(&{args[0]}).fetch_one(&{receiver}).await"
                    ".map_err(|e| AppError::new(StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))?"
                )
            if call.method == "fetch_scalar_str" and len(args) == 1:
                return (
                    f"sqlx::query_scalar::<_, String>(&{args[0]}).fetch_one(&{receiver}).await"
                    ".map_err(|e| AppError::new(StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))?"
                )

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

    def _emit_call(self, call: CallExpr) -> str:
        """Emit builtin, httpx, model constructor, or function call expressions."""
        if call.callee == "len" and len(call.positional_args) == 1:
            return f"({self._emit_expr(call.positional_args[0])}.len() as i64)"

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
        if self._module.uses_database or shared_state_inner is not None:
            init_fields: list[str] = []
            if self._module.uses_database:
                state_init_lines.append(
                    '    let db_url = std::env::var("DATABASE_URL")'
                    '.unwrap_or_else(|_| "sqlite::memory:".to_string());\n'
                    "    let db = sqlx::SqlitePool::connect(&db_url)\n"
                    '        .await\n        .expect("failed to connect database");'
                )
                init_fields.append("db")
            if shared_state_inner is not None:
                state_init_lines.append(
                    "    let shared_state = std::sync::Arc::new("
                    f"tokio::sync::RwLock::new({shared_state_inner.to_rust()}::default()));"
                )
                init_fields.append("shared_state")
            state_init_lines.append(
                f"    let pycast_state = PyCastAppState {{ {', '.join(init_fields)} }};"
            )
            state_layer = "\n        .with_state(pycast_state)"

        route_registrations: list[str] = []
        for route in self._module.routes:
            axum_path = _escape_rust_string(_axum_route_path(route.path))
            method_fn = route.method.value
            route_registrations.append(
                f"        .route({axum_path}, {method_fn}({route.handler.name}))"
            )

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
