"""Strict Python AST parser producing PyCast Intermediate Representation."""

import ast
from pathlib import Path

from pycast.domain.errors import SourceLocation, TypeCheckError, UnsupportedSyntaxError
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
    EnumVariantIR,
    ExprIR,
    ExprStmt,
    FieldConstraints,
    FieldIR,
    FieldValidatorIR,
    ForIterStmt,
    ForRangeStmt,
    FStringExpr,
    FunctionIR,
    GeneratorExpr,
    HttpMethod,
    IfStmt,
    IndexExpr,
    LambdaExpr,
    ListCompExpr,
    ListLiteralExpr,
    LiteralExpr,
    MatchCaseIR,
    MatchStmt,
    MethodCallExpr,
    ModelIR,
    ModuleIR,
    OrmAnnotationIR,
    OrmColumnRefExpr,
    OrmFilterExpr,
    OrmSubqueryExpr,
    ParamIR,
    PermissionIR,
    RaiseHttpExceptionStmt,
    ReturnStmt,
    RouteIR,
    RouterIncludeIR,
    SerializerMethodIR,
    SetCompExpr,
    SliceExpr,
    StatementIR,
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
from pycast.plugins.drf_plugin import (
    DRF_EXCEPTION_STATUS,
    DRF_FIELD_TYPE_MAP,
    DRF_STATUS_CODES,
    normalize_django_path,
)
from pycast.plugins.registry import PluginRegistry

ALLOWED_IMPORT_MODULES = frozenset(
    {
        "typing",
        "pydantic",
        "pydantic_settings",
        "fastapi",
        "__future__",
        "enum",
        "uuid",
        "datetime",
        "decimal",
        "dataclasses",
        "httpx",
        "pycast",
    }
)

FORBIDDEN_DYNAMIC_CALLS = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "__import__",
    }
)

PRIMITIVE_TYPE_MAP: dict[str, PrimitiveKind] = {
    "int": PrimitiveKind.INT,
    "float": PrimitiveKind.FLOAT,
    "str": PrimitiveKind.STR,
    "bool": PrimitiveKind.BOOL,
    "None": PrimitiveKind.NONE,
    "UUID": PrimitiveKind.UUID,
    "datetime": PrimitiveKind.DATETIME,
    "Decimal": PrimitiveKind.DECIMAL,
    "EmailStr": PrimitiveKind.EMAIL_STR,
    "Database": PrimitiveKind.DATABASE,
    "BackgroundTasks": PrimitiveKind.BACKGROUND_TASKS,
    "UploadFile": PrimitiveKind.UPLOAD_FILE,
}

BINARY_OP_MAP: dict[type[ast.operator], str] = {
    ast.Add: "+",
    ast.Sub: "-",
    ast.Mult: "*",
    ast.Div: "/",
    ast.FloorDiv: "//",
    ast.Mod: "%",
}

COMPARE_OP_MAP: dict[type[ast.cmpop], str] = {
    ast.Eq: "==",
    ast.NotEq: "!=",
    ast.Lt: "<",
    ast.LtE: "<=",
    ast.Gt: ">",
    ast.GtE: ">=",
    ast.In: "in",
    ast.NotIn: "not_in",
}

BOOL_OP_MAP: dict[type[ast.boolop], str] = {
    ast.And: "&&",
    ast.Or: "||",
}

UNARY_OP_MAP: dict[type[ast.unaryop], str] = {
    ast.Not: "!",
    ast.USub: "-",
    ast.UAdd: "+",
}


class StrictPythonParser:
    """Parses strictly typed Python source code into a PyCast ModuleIR."""

    def __init__(
        self,
        file_path: str,
        base_dir: Path | None = None,
        plugins: PluginRegistry | None = None,
        infer_types: bool = False,
    ) -> None:
        """Initialize parser bound to a source file path, project root, and plugin registry."""
        self._file_path = file_path
        self._base_dir = base_dir.resolve() if base_dir is not None else None
        self._plugins = plugins or PluginRegistry.with_builtins()
        self._infer_types = infer_types
        self._app_var: str | None = None
        self._router_prefixes: dict[str, str] = {}
        self._router_includes: list[RouterIncludeIR] = []
        self._drf_api_views: dict[
            str,
            tuple[
                list[HttpMethod],
                FunctionIR,
                bool,
                tuple[str, ...],
                int,
                int | None,
                bool,
                bool,
                bool,
            ],
        ] = {}
        self._drf_class_views: dict[
            str,
            list[
                tuple[
                    HttpMethod,
                    str,
                    FunctionIR,
                    bool,
                    tuple[str, ...],
                    int | None,
                    int,
                    int | None,
                    bool,
                    bool,
                    bool,
                ]
            ],
        ] = {}
        self._drf_url_bindings: list[tuple[str, str, bool]] = []
        self._drf_routers: set[str] = set()
        self._drf_paginations: dict[str, int] = {}
        self._drf_permissions: dict[str, PermissionIR] = {}
        self._drf_throttles: dict[str, int] = {
            "UserRateThrottle": 60,
            "AnonRateThrottle": 30,
        }
        self._local_imports: list[str] = []
        self._imported_modules: set[str] = set()
        self._cors: CorsConfig | None = None
        self._uses_httpx: bool = False
        self._uses_database: bool = False
        self._uses_shared_state: bool = False
        self._uses_jwt: bool = False
        self._uses_multipart: bool = False
        self._uses_throttle: bool = False
        self._uses_chrono: bool = False

    def parse(self, source: str, module_name: str) -> ModuleIR:
        """Parse Python source text into a validated ModuleIR."""
        try:
            tree = ast.parse(source, filename=self._file_path)
        except SyntaxError as exc:
            location = SourceLocation(
                file_path=self._file_path,
                line=exc.lineno or 1,
                column=exc.offset or 0,
            )
            raise UnsupportedSyntaxError(f"Python syntax error: {exc.msg}", location) from exc

        models: list[ModelIR] = []
        enums: list[EnumIR] = []
        traits: list[TraitIR] = []
        functions: list[FunctionIR] = []
        routes: list[RouteIR] = []

        for node in tree.body:
            if self._is_docstring_stmt(node):
                continue
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                self._validate_import(node)
                continue
            if isinstance(node, ast.Assign):
                self._parse_top_level_assign(node)
                continue
            if isinstance(node, ast.Expr) and (
                self._try_parse_middleware(node.value)
                or self._try_parse_include_router(node.value)
                or self._try_parse_drf_router_register(node.value)
            ):
                continue
            if isinstance(node, ast.ClassDef):
                parsed_enum = self._try_parse_enum(node)
                if parsed_enum is not None:
                    enums.append(parsed_enum)
                    continue
                parsed_trait = self._try_parse_trait(node)
                if parsed_trait is not None:
                    traits.append(parsed_trait)
                    continue
                cmd_fn = self._try_parse_django_command(node)
                if cmd_fn is not None:
                    functions.append(cmd_fn)
                    continue
                if self._try_parse_drf_config_class(node) or self._try_parse_drf_class_view(node):
                    continue
                models.append(self._parse_model(node))
                continue
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if self._try_parse_drf_api_view(node):
                    continue
                route = self._try_parse_route(node)
                if route is not None:
                    routes.append(route)
                else:
                    functions.append(self._parse_function(node))
                continue
            raise UnsupportedSyntaxError(
                f"Unsupported top-level statement '{type(node).__name__}'",
                self._loc(node),
            )

        routes.extend(self._resolve_drf_urlpatterns())

        return ModuleIR(
            name=module_name,
            app_var=self._app_var,
            models=tuple(models),
            enums=tuple(enums),
            traits=tuple(traits),
            permissions=tuple(self._drf_permissions.values()),
            functions=tuple(functions),
            routes=tuple(routes),
            local_imports=tuple(self._local_imports),
            imported_modules=tuple(sorted(self._imported_modules)),
            router_prefixes=tuple(self._router_prefixes.items()),
            router_includes=tuple(self._router_includes),
            cors=self._cors,
            uses_httpx=self._uses_httpx,
            uses_database=self._uses_database,
            uses_shared_state=self._uses_shared_state,
            uses_jwt=self._uses_jwt,
            uses_multipart=self._uses_multipart,
            uses_throttle=self._uses_throttle,
            uses_chrono=self._uses_chrono,
        )

    def _loc(self, node: ast.AST) -> SourceLocation:
        """Build a SourceLocation from an AST node."""
        return SourceLocation(
            file_path=self._file_path,
            line=getattr(node, "lineno", 1),
            column=getattr(node, "col_offset", 0),
        )

    @staticmethod
    def _is_docstring_stmt(node: ast.stmt) -> bool:
        """Return True when statement is a standalone string docstring."""
        return (
            isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        )

    def _validate_import(self, node: ast.Import | ast.ImportFrom) -> None:
        """Ensure only PyCast-supported, plugin, or local project modules are imported."""
        allowed = ALLOWED_IMPORT_MODULES | self._plugins.allowed_modules()
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in allowed:
                    self._imported_modules.add(root)
                    if root == "httpx":
                        self._uses_httpx = True
                    continue
                if self._has_local_module(alias.name):
                    self._local_imports.append(alias.name)
                    continue
                raise UnsupportedSyntaxError(
                    f"Unsupported import '{alias.name}'. "
                    "Register a PyCastPlugin to map this library to a Rust crate.",
                    self._loc(node),
                )
            return

        full_module = node.module or ""
        root = full_module.split(".")[0]
        if root in allowed:
            self._imported_modules.add(root)
            if root == "httpx":
                self._uses_httpx = True
            return
        if full_module and self._has_local_module(full_module):
            self._local_imports.append(full_module)
            return
        raise UnsupportedSyntaxError(
            f"Unsupported import from '{node.module}'. "
            "Register a PyCastPlugin to map this library to a Rust crate.",
            self._loc(node),
        )

    def _has_local_module(self, dotted_name: str) -> bool:
        """Return True when a dotted module name resolves to a local .py file inside base_dir."""
        if self._base_dir is None or not dotted_name:
            return False
        parts = dotted_name.split(".")
        candidate = (self._base_dir.joinpath(*parts)).with_suffix(".py").resolve()
        try:
            candidate.relative_to(self._base_dir)
        except ValueError:
            return False
        return candidate.is_file()

    def _parse_top_level_assign(self, node: ast.Assign) -> None:
        """Recognize FastAPI and APIRouter instantiations at module scope."""
        if (
            len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == "urlpatterns"
        ):
            self._parse_urlpatterns_expr(node.value)
            return

        if (
            len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
        ):
            target_name = node.targets[0].id
            callee = node.value.func.id
            if callee == "FastAPI":
                self._app_var = target_name
                return
            if callee in {"DefaultRouter", "SimpleRouter"}:
                self._drf_routers.add(target_name)
                return
            if callee == "APIRouter":
                prefix = ""
                for kw in node.value.keywords:
                    if kw.arg == "prefix":
                        if not isinstance(kw.value, ast.Constant) or not isinstance(
                            kw.value.value, str
                        ):
                            raise TypeCheckError(
                                "APIRouter prefix must be a string literal.",
                                self._loc(kw),
                            )
                        prefix = kw.value.value
                self._router_prefixes[target_name] = prefix
                return

        raise UnsupportedSyntaxError(
            "Top-level untyped assignment is not allowed. "
            "Only 'app = FastAPI(...)' or 'router = APIRouter(...)' are supported.",
            self._loc(node),
        )

    def _try_parse_drf_router_register(self, expr: ast.expr) -> bool:
        """Recognize router.register('prefix', MyViewSet) on DRF DefaultRouter/SimpleRouter."""
        if (
            not isinstance(expr, ast.Call)
            or not isinstance(expr.func, ast.Attribute)
            or not isinstance(expr.func.value, ast.Name)
            or expr.func.value.id not in self._drf_routers
            or expr.func.attr != "register"
            or len(expr.args) < 2
            or not isinstance(expr.args[0], ast.Constant)
            or not isinstance(expr.args[0].value, str)
            or not isinstance(expr.args[1], ast.Name)
        ):
            return False
        route_path = normalize_django_path(expr.args[0].value)
        self._drf_url_bindings.append((route_path, expr.args[1].id, True))
        return True

    def _try_parse_drf_config_class(self, node: ast.ClassDef) -> bool:
        """Recognize DRF PageNumberPagination and RateThrottle configuration classes."""
        base_names = [self._extract_base_name(base) for base in node.bases]
        if "PageNumberPagination" in base_names or "LimitOffsetPagination" in base_names:
            page_size = 10
            for stmt in node.body:
                if (
                    isinstance(stmt, ast.Assign)
                    and len(stmt.targets) == 1
                    and isinstance(stmt.targets[0], ast.Name)
                    and stmt.targets[0].id == "page_size"
                    and isinstance(stmt.value, ast.Constant)
                    and isinstance(stmt.value.value, int)
                ):
                    page_size = stmt.value.value
            self._drf_paginations[node.name] = page_size
            return True

        if "BasePermission" in base_names:
            for stmt in node.body:
                if isinstance(stmt, ast.FunctionDef) and stmt.name == "has_permission":
                    clean_args = [a for a in stmt.args.args if a.arg not in {"self", "request"}]
                    stripped = ast.FunctionDef(
                        name=f"perm_{node.name.lower()}",
                        args=ast.arguments(
                            posonlyargs=[],
                            args=clean_args,
                            kwonlyargs=[],
                            kw_defaults=[],
                            defaults=[],
                        ),
                        body=stmt.body,
                        decorator_list=[],
                        returns=stmt.returns or ast.Name(id="bool", ctx=ast.Load()),
                        type_comment=None,
                        type_params=[],
                    )
                    ast.copy_location(stripped, stmt)
                    self._drf_permissions[node.name] = PermissionIR(
                        name=node.name,
                        func=self._parse_function(stripped),
                    )
                    return True
            return True

        if "UserRateThrottle" in base_names or "AnonRateThrottle" in base_names:
            rpm = 60
            for stmt in node.body:
                if (
                    isinstance(stmt, ast.Assign)
                    and len(stmt.targets) == 1
                    and isinstance(stmt.targets[0], ast.Name)
                    and stmt.targets[0].id == "rate"
                    and isinstance(stmt.value, ast.Constant)
                    and isinstance(stmt.value.value, str)
                ):
                    rpm = self._parse_throttle_rate(stmt.value.value)
            self._drf_throttles[node.name] = rpm
            return True
        return False

    @staticmethod
    def _parse_throttle_rate(rate_str: str) -> int:
        """Parse DRF throttle rate such as '10/min' or '120/hour' into requests per minute."""
        parts = rate_str.split("/")
        if len(parts) != 2 or not parts[0].strip().isdigit():
            return 60
        count = int(parts[0].strip())
        unit = parts[1].strip().lower()
        if unit.startswith("s"):
            return count * 60
        if unit.startswith("h"):
            return max(1, count // 60)
        return count

    def _parse_urlpatterns_expr(self, expr: ast.expr) -> None:
        """Parse urlpatterns = [...], router.urls, or [...] + router.urls."""
        if isinstance(expr, ast.List):
            self._parse_urlpatterns(expr)
            return
        if isinstance(expr, ast.Attribute) and expr.attr == "urls":
            return
        if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
            self._parse_urlpatterns_expr(expr.left)
            self._parse_urlpatterns_expr(expr.right)
            return
        raise UnsupportedSyntaxError(
            "urlpatterns must be a list of path(...) calls and/or router.urls.",
            self._loc(expr),
        )

    def _parse_urlpatterns(self, list_node: ast.List) -> None:
        """Parse Django urlpatterns = [path('route/', view), ...]."""
        for element in list_node.elts:
            if (
                not isinstance(element, ast.Call)
                or not isinstance(element.func, ast.Name)
                or element.func.id != "path"
                or len(element.args) < 2
                or not isinstance(element.args[0], ast.Constant)
                or not isinstance(element.args[0].value, str)
            ):
                raise UnsupportedSyntaxError(
                    "urlpatterns entries must be path('route/', view) calls.",
                    self._loc(element),
                )
            route_path = normalize_django_path(element.args[0].value)
            target = element.args[1]
            if isinstance(target, ast.Name):
                self._drf_url_bindings.append((route_path, target.id, False))
            elif (
                isinstance(target, ast.Call)
                and isinstance(target.func, ast.Attribute)
                and target.func.attr == "as_view"
                and isinstance(target.func.value, ast.Name)
            ):
                self._drf_url_bindings.append((route_path, target.func.value.id, True))
            else:
                raise UnsupportedSyntaxError(
                    "path() target must be a view function or ClassView.as_view().",
                    self._loc(target),
                )

    def _resolve_drf_urlpatterns(self) -> list[RouteIR]:
        """Bind parsed DRF function views, APIViews, GenericViews, and ViewSets to URLs."""
        resolved: list[RouteIR] = []
        for base_path, target_name, is_class_view in self._drf_url_bindings:
            if not is_class_view and target_name in self._drf_api_views:
                (
                    methods,
                    handler,
                    requires_auth,
                    custom_perms,
                    status_code,
                    throttle_rpm,
                    uses_user,
                    uses_qp,
                    uses_meta,
                ) = self._drf_api_views[target_name]
                for index, method in enumerate(methods):
                    fn_name = handler.name if index == 0 else f"{handler.name}_{method.value}"
                    bound_handler = FunctionIR(
                        name=fn_name,
                        params=handler.params,
                        return_type=handler.return_type,
                        body=handler.body,
                        is_async=handler.is_async,
                        location=handler.location,
                    )
                    resolved.append(
                        RouteIR(
                            method=method,
                            path=base_path,
                            handler=bound_handler,
                            status_code=status_code,
                            requires_auth=requires_auth,
                            custom_permissions=custom_perms,
                            throttle_rpm=throttle_rpm,
                            uses_request_user=uses_user or bool(custom_perms),
                            uses_request_query_params=uses_qp,
                            uses_request_meta=uses_meta,
                            location=handler.location,
                        )
                    )
            elif is_class_view and target_name in self._drf_class_views:
                for (
                    method,
                    suffix,
                    handler,
                    requires_auth,
                    custom_perms,
                    page_size,
                    status_code,
                    throttle_rpm,
                    uses_user,
                    uses_qp,
                    uses_meta,
                ) in self._drf_class_views[target_name]:
                    full_path = (
                        f"{base_path.rstrip('/')}/{suffix.lstrip('/')}" if suffix else base_path
                    )
                    resolved.append(
                        RouteIR(
                            method=method,
                            path=full_path,
                            handler=handler,
                            status_code=status_code,
                            requires_auth=requires_auth,
                            custom_permissions=custom_perms,
                            page_size=page_size,
                            throttle_rpm=throttle_rpm,
                            uses_request_user=uses_user or bool(custom_perms),
                            uses_request_query_params=uses_qp,
                            uses_request_meta=uses_meta,
                            location=handler.location,
                        )
                    )
        return resolved

    @staticmethod
    def _detect_request_attrs(stmts: list[ast.stmt]) -> tuple[bool, bool, bool]:
        """Detect whether a DRF handler accesses request.user, query_params, or META."""
        uses_user = False
        uses_qp = False
        uses_meta = False
        for node in ast.walk(ast.Module(body=stmts, type_ignores=[])):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "request"
            ):
                if node.attr == "user":
                    uses_user = True
                elif node.attr == "query_params":
                    uses_qp = True
                elif node.attr == "META":
                    uses_meta = True
        return uses_user, uses_qp, uses_meta

    def _try_parse_drf_api_view(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        """Parse DRF @api_view with optional @permission_classes and @throttle_classes."""
        methods: list[HttpMethod] | None = None
        requires_auth = False
        custom_perms: list[str] = []
        throttle_rpm: int | None = None

        for decorator in node.decorator_list:
            if (
                isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Name)
                and decorator.func.id == "api_view"
                and decorator.args
                and isinstance(decorator.args[0], ast.List)
            ):
                parsed_methods: list[HttpMethod] = []
                for el in decorator.args[0].elts:
                    if isinstance(el, ast.Constant) and isinstance(el.value, str):
                        parsed_methods.append(HttpMethod(el.value.lower()))
                methods = parsed_methods
            elif (
                isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Name)
                and decorator.func.id == "permission_classes"
                and decorator.args
                and isinstance(decorator.args[0], ast.List)
            ):
                for el in decorator.args[0].elts:
                    if isinstance(el, ast.Name):
                        if el.id == "IsAuthenticated":
                            requires_auth = True
                            self._uses_jwt = True
                        elif el.id in self._drf_permissions:
                            custom_perms.append(el.id)
                            self._uses_jwt = True
            elif (
                isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Name)
                and decorator.func.id == "throttle_classes"
                and decorator.args
                and isinstance(decorator.args[0], ast.List)
            ):
                for el in decorator.args[0].elts:
                    if isinstance(el, ast.Name) and el.id in self._drf_throttles:
                        throttle_rpm = self._drf_throttles[el.id]
                        self._uses_throttle = True

        if methods is None:
            return False

        uses_user, uses_qp, uses_meta = self._detect_request_attrs(node.body)
        if uses_user:
            self._uses_jwt = True
        clean_args = [arg for arg in node.args.args if arg.arg != "request"]
        status_code = self._detect_response_status(node.body)
        stripped_fn = ast.FunctionDef(
            name=node.name,
            args=ast.arguments(
                posonlyargs=[],
                args=clean_args,
                kwonlyargs=[],
                kw_defaults=[],
                defaults=node.args.defaults,
            ),
            body=node.body,
            decorator_list=[],
            returns=node.returns,
            type_comment=None,
            type_params=[],
        )
        ast.copy_location(stripped_fn, node)
        handler = self._parse_function(stripped_fn)
        self._drf_api_views[node.name] = (
            methods,
            handler,
            requires_auth,
            tuple(custom_perms),
            status_code,
            throttle_rpm,
            uses_user,
            uses_qp,
            uses_meta,
        )
        return True

    def _try_parse_drf_class_view(self, node: ast.ClassDef) -> bool:
        """Parse DRF APIView, GenericViews, ViewSet, and ModelViewSet classes."""
        base_names = [self._extract_base_name(base) for base in node.bases]
        generic_bases = {
            "ListAPIView",
            "CreateAPIView",
            "ListCreateAPIView",
            "RetrieveAPIView",
            "RetrieveUpdateDestroyAPIView",
        }
        is_api_view = "APIView" in base_names
        is_generic = any(b in generic_bases for b in base_names)
        is_viewset = "ViewSet" in base_names or "ModelViewSet" in base_names
        is_model_viewset = "ModelViewSet" in base_names
        if not is_api_view and not is_viewset and not is_generic:
            return False

        requires_auth = False
        custom_perms: list[str] = []
        page_size: int | None = None
        throttle_rpm: int | None = None
        serializer_class: str | None = None
        table_name: str | None = None
        search_fields: list[str] = []
        ordering_fields: list[str] = []
        entries: list[
            tuple[
                HttpMethod,
                str,
                FunctionIR,
                bool,
                tuple[str, ...],
                int | None,
                int,
                int | None,
                bool,
                bool,
                bool,
            ]
        ] = []
        defined_actions: set[str] = set()

        viewset_map: dict[str, tuple[HttpMethod, str, int]] = {
            "list": (HttpMethod.GET, "", 200),
            "create": (HttpMethod.POST, "", 201),
            "retrieve": (HttpMethod.GET, "{pk}", 200),
            "update": (HttpMethod.PUT, "{pk}", 200),
            "partial_update": (HttpMethod.PATCH, "{pk}", 200),
            "destroy": (HttpMethod.DELETE, "{pk}", 204),
        }

        for stmt in node.body:
            if not (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1):
                continue
            if not isinstance(stmt.targets[0], ast.Name):
                continue
            attr = stmt.targets[0].id
            if attr == "permission_classes" and isinstance(stmt.value, ast.List):
                for el in stmt.value.elts:
                    if isinstance(el, ast.Name):
                        if el.id == "IsAuthenticated":
                            requires_auth = True
                            self._uses_jwt = True
                        elif el.id in self._drf_permissions:
                            custom_perms.append(el.id)
                            self._uses_jwt = True
            elif attr == "pagination_class" and isinstance(stmt.value, ast.Name):
                page_size = self._drf_paginations.get(stmt.value.id, 10)
            elif attr == "search_fields" and isinstance(stmt.value, ast.List):
                search_fields = [
                    el.value
                    for el in stmt.value.elts
                    if isinstance(el, ast.Constant) and isinstance(el.value, str)
                ]
            elif attr == "ordering_fields" and isinstance(stmt.value, ast.List):
                ordering_fields = [
                    el.value
                    for el in stmt.value.elts
                    if isinstance(el, ast.Constant) and isinstance(el.value, str)
                ]
            elif attr == "throttle_classes" and isinstance(stmt.value, ast.List):
                for el in stmt.value.elts:
                    if isinstance(el, ast.Name) and el.id in self._drf_throttles:
                        throttle_rpm = self._drf_throttles[el.id]
                        self._uses_throttle = True
            elif attr == "serializer_class" and isinstance(stmt.value, ast.Name):
                serializer_class = stmt.value.id
            elif (
                attr == "table_name"
                and isinstance(stmt.value, ast.Constant)
                and isinstance(stmt.value.value, str)
            ):
                table_name = stmt.value.value

        custom_perms_tuple = tuple(custom_perms)

        for stmt in node.body:
            if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            action_info = self._try_extract_drf_action(stmt)
            if action_info is not None:
                act_methods, act_suffix = action_info
                uses_user, uses_qp, uses_meta = self._detect_request_attrs(stmt.body)
                if uses_user:
                    self._uses_jwt = True
                detected_status = self._detect_response_status(stmt.body, default=200)
                clean_args = [arg for arg in stmt.args.args if arg.arg not in {"self", "request"}]
                for idx, act_method in enumerate(act_methods):
                    h_name = (
                        f"{node.name.lower()}_{stmt.name}"
                        if idx == 0
                        else f"{node.name.lower()}_{stmt.name}_{act_method.value}"
                    )
                    stripped = ast.FunctionDef(
                        name=h_name,
                        args=ast.arguments(
                            posonlyargs=[],
                            args=clean_args,
                            kwonlyargs=[],
                            kw_defaults=[],
                            defaults=stmt.args.defaults,
                        ),
                        body=stmt.body,
                        decorator_list=[],
                        returns=stmt.returns,
                        type_comment=None,
                        type_params=[],
                    )
                    ast.copy_location(stripped, stmt)
                    handler = self._parse_function(stripped)
                    entries.append(
                        (
                            act_method,
                            act_suffix,
                            handler,
                            requires_auth,
                            custom_perms_tuple,
                            None,
                            detected_status,
                            throttle_rpm,
                            uses_user,
                            uses_qp,
                            uses_meta,
                        )
                    )
                continue

            method_name = stmt.name.lower()
            suffix = ""
            default_status = 200
            if is_api_view or is_generic:
                try:
                    http_method = HttpMethod(method_name)
                except ValueError:
                    continue
                defined_actions.add(method_name)
            else:
                mapped = viewset_map.get(method_name)
                if mapped is None:
                    continue
                http_method, suffix, default_status = mapped
                defined_actions.add(method_name)

            uses_user, uses_qp, uses_meta = self._detect_request_attrs(stmt.body)
            if uses_user:
                self._uses_jwt = True
            detected_status = self._detect_response_status(stmt.body, default=default_status)
            clean_args = [arg for arg in stmt.args.args if arg.arg not in {"self", "request"}]
            handler_name = f"{node.name.lower()}_{stmt.name}"
            stripped = ast.FunctionDef(
                name=handler_name,
                args=ast.arguments(
                    posonlyargs=[],
                    args=clean_args,
                    kwonlyargs=[],
                    kw_defaults=[],
                    defaults=stmt.args.defaults,
                ),
                body=stmt.body,
                decorator_list=[],
                returns=stmt.returns,
                type_comment=None,
                type_params=[],
            )
            ast.copy_location(stripped, stmt)
            handler = self._parse_function(stripped)
            apply_page = page_size if method_name in {"list", "get"} else None
            entries.append(
                (
                    http_method,
                    suffix,
                    handler,
                    requires_auth,
                    custom_perms_tuple,
                    apply_page,
                    detected_status,
                    throttle_rpm,
                    uses_user,
                    uses_qp,
                    uses_meta,
                )
            )

        if (is_model_viewset or is_generic) and serializer_class is not None:
            resolved_table = (
                table_name or f"{serializer_class.lower().replace('serializer', '')}s"
            )
            entries.extend(
                self._synthesize_drf_crud_handlers(
                    node.name,
                    base_names,
                    serializer_class,
                    resolved_table,
                    defined_actions,
                    requires_auth,
                    custom_perms_tuple,
                    page_size,
                    throttle_rpm,
                    search_fields,
                    ordering_fields,
                )
            )

        self._drf_class_views[node.name] = entries
        return True

    def _try_extract_drf_action(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
    ) -> tuple[list[HttpMethod], str] | None:
        """Parse DRF @action(detail=True/False, methods=['post'], url_path='...')."""
        for decorator in node.decorator_list:
            if (
                isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Name)
                and decorator.func.id == "action"
            ):
                detail = False
                methods = [HttpMethod.GET]
                url_path = node.name.replace("_", "-")
                for kw in decorator.keywords:
                    if kw.arg == "detail" and isinstance(kw.value, ast.Constant):
                        detail = bool(kw.value.value)
                    elif kw.arg == "methods" and isinstance(kw.value, ast.List):
                        methods = [
                            HttpMethod(el.value.lower())
                            for el in kw.value.elts
                            if isinstance(el, ast.Constant) and isinstance(el.value, str)
                        ]
                    elif (
                        kw.arg == "url_path"
                        and isinstance(kw.value, ast.Constant)
                        and isinstance(kw.value.value, str)
                    ):
                        url_path = kw.value.value.strip("/")
                suffix = f"{{pk}}/{url_path}" if detail else url_path
                return methods, suffix
        return None

    def _synthesize_drf_crud_handlers(
        self,
        class_name: str,
        base_names: list[str],
        serializer_class: str,
        table_name: str,
        defined_actions: set[str],
        requires_auth: bool,
        custom_perms: tuple[str, ...],
        page_size: int | None,
        throttle_rpm: int | None,
        search_fields: list[str],
        ordering_fields: list[str],
    ) -> list[
        tuple[
            HttpMethod,
            str,
            FunctionIR,
            bool,
            tuple[str, ...],
            int | None,
            int,
            int | None,
            bool,
            bool,
            bool,
        ]
    ]:
        """Auto-generate SQLx CRUD handlers with SearchFilter, OrderingFilter, and Pagination."""
        synthesized: list[
            tuple[
                HttpMethod,
                str,
                FunctionIR,
                bool,
                tuple[str, ...],
                int | None,
                int,
                int | None,
                bool,
                bool,
                bool,
            ]
        ] = []
        db_param = ParamIR(name="db", py_type=PrimitiveType(PrimitiveKind.DATABASE))
        pk_param = ParamIR(name="pk", py_type=PrimitiveType(PrimitiveKind.INT))
        model_ref = ModelRefType(name=serializer_class)

        want_list = any(
            b in {"ModelViewSet", "ListAPIView", "ListCreateAPIView"} for b in base_names
        )
        want_retrieve = any(
            b in {"ModelViewSet", "RetrieveAPIView", "RetrieveUpdateDestroyAPIView"}
            for b in base_names
        )
        want_destroy = any(
            b in {"ModelViewSet", "RetrieveUpdateDestroyAPIView"} for b in base_names
        )

        if want_list and "list" not in defined_actions and "get" not in defined_actions:
            self._uses_database = True
            order_clause = f" ORDER BY {ordering_fields[0]}" if ordering_fields else ""
            if search_fields:
                first_col = search_fields[0]
                query_sql = f"SELECT * FROM {table_name} WHERE {first_col} LIKE $1{order_clause}"
                list_body: tuple[StatementIR, ...] = (
                    VarDeclStmt(
                        name="search_term",
                        py_type=PrimitiveType(PrimitiveKind.STR),
                        value=MethodCallExpr(
                            receiver=VarExpr("__req_query"),
                            method="get",
                            args=(LiteralExpr("search"), LiteralExpr("")),
                        ),
                    ),
                    VarDeclStmt(
                        name="like_pattern",
                        py_type=PrimitiveType(PrimitiveKind.STR),
                        value=FStringExpr(template="%{}%", args=(VarExpr("search_term"),)),
                    ),
                    ReturnStmt(
                        value=MethodCallExpr(
                            receiver=VarExpr("db"),
                            method="fetch_all_as",
                            args=(
                                VarExpr(serializer_class),
                                LiteralExpr(query_sql),
                                ListLiteralExpr(elements=(VarExpr("like_pattern"),)),
                            ),
                        )
                    ),
                )
            else:
                list_body = (
                    ReturnStmt(
                        value=MethodCallExpr(
                            receiver=VarExpr("db"),
                            method="fetch_all_as",
                            args=(
                                VarExpr(serializer_class),
                                LiteralExpr(f"SELECT * FROM {table_name}{order_clause}"),
                            ),
                        )
                    ),
                )
            list_fn = FunctionIR(
                name=f"{class_name.lower()}_list",
                params=(db_param,),
                return_type=ListType(element=model_ref),
                body=list_body,
                is_async=True,
            )
            synthesized.append(
                (
                    HttpMethod.GET,
                    "",
                    list_fn,
                    requires_auth,
                    custom_perms,
                    page_size,
                    200,
                    throttle_rpm,
                    False,
                    bool(search_fields) or page_size is not None,
                    False,
                )
            )

        if want_retrieve and "retrieve" not in defined_actions:
            self._uses_database = True
            ret_fn = FunctionIR(
                name=f"{class_name.lower()}_retrieve",
                params=(pk_param, db_param),
                return_type=model_ref,
                body=(
                    ReturnStmt(
                        value=MethodCallExpr(
                            receiver=VarExpr("db"),
                            method="fetch_one_as",
                            args=(
                                VarExpr(serializer_class),
                                LiteralExpr(f"SELECT * FROM {table_name} WHERE id = $1"),
                                ListLiteralExpr(elements=(VarExpr("pk"),)),
                            ),
                        )
                    ),
                ),
                is_async=True,
            )
            synthesized.append(
                (
                    HttpMethod.GET,
                    "{pk}",
                    ret_fn,
                    requires_auth,
                    custom_perms,
                    None,
                    200,
                    throttle_rpm,
                    False,
                    False,
                    False,
                )
            )

        if want_destroy and "destroy" not in defined_actions and "delete" not in defined_actions:
            self._uses_database = True
            del_fn = FunctionIR(
                name=f"{class_name.lower()}_destroy",
                params=(pk_param, db_param),
                return_type=PrimitiveType(PrimitiveKind.NONE),
                body=(
                    ExprStmt(
                        expr=MethodCallExpr(
                            receiver=VarExpr("db"),
                            method="execute",
                            args=(
                                LiteralExpr(f"DELETE FROM {table_name} WHERE id = $1"),
                                ListLiteralExpr(elements=(VarExpr("pk"),)),
                            ),
                        )
                    ),
                    ReturnStmt(value=None),
                ),
                is_async=True,
            )
            synthesized.append(
                (
                    HttpMethod.DELETE,
                    "{pk}",
                    del_fn,
                    requires_auth,
                    custom_perms,
                    None,
                    204,
                    throttle_rpm,
                    False,
                    False,
                    False,
                )
            )

        return synthesized

    @staticmethod
    def _extract_base_name(base: ast.expr) -> str:
        """Return simple or attribute base class name (e.g. serializers.Serializer)."""
        if isinstance(base, ast.Name):
            return base.id
        if isinstance(base, ast.Attribute):
            return base.attr
        return ""

    @staticmethod
    def _detect_response_status(stmts: list[ast.stmt], default: int = 200) -> int:
        """Scan return Response(..., status=...) calls to determine route HTTP status code."""
        for node in ast.walk(ast.Module(body=stmts, type_ignores=[])):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "Response"
            ):
                for kw in node.keywords:
                    if kw.arg == "status":
                        if isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, int):
                            return kw.value.value
                        if (
                            isinstance(kw.value, ast.Attribute)
                            and kw.value.attr in DRF_STATUS_CODES
                        ):
                            return DRF_STATUS_CODES[kw.value.attr]
        return default

    def _try_parse_include_router(self, expr: ast.expr) -> bool:
        """Recognize app.include_router(router, prefix=...) calls."""
        if (
            not isinstance(expr, ast.Call)
            or not isinstance(expr.func, ast.Attribute)
            or not isinstance(expr.func.value, ast.Name)
            or expr.func.value.id != self._app_var
            or expr.func.attr != "include_router"
        ):
            return False

        if not expr.args or not isinstance(expr.args[0], ast.Name):
            raise TypeCheckError(
                "include_router() requires a router variable as its first argument.",
                self._loc(expr),
            )

        prefix = ""
        for kw in expr.keywords:
            if kw.arg == "prefix":
                if not isinstance(kw.value, ast.Constant) or not isinstance(kw.value.value, str):
                    raise TypeCheckError(
                        "include_router prefix must be a string literal.",
                        self._loc(kw),
                    )
                prefix = kw.value.value

        self._router_includes.append(
            RouterIncludeIR(
                router_var=expr.args[0].id,
                prefix=prefix,
                location=self._loc(expr),
            )
        )
        return True

    def _try_parse_middleware(self, expr: ast.expr) -> bool:
        """Recognize app.add_middleware(CORSMiddleware, ...) calls."""
        if (
            not isinstance(expr, ast.Call)
            or not isinstance(expr.func, ast.Attribute)
            or not isinstance(expr.func.value, ast.Name)
            or expr.func.value.id != self._app_var
            or expr.func.attr != "add_middleware"
        ):
            return False

        if (
            not expr.args
            or not isinstance(expr.args[0], ast.Name)
            or expr.args[0].id != "CORSMiddleware"
        ):
            raise UnsupportedSyntaxError(
                "Only 'CORSMiddleware' is supported in app.add_middleware(...).",
                self._loc(expr),
            )

        allow_origins: tuple[str, ...] = ("*",)
        allow_methods: tuple[str, ...] = ("*",)
        allow_headers: tuple[str, ...] = ("*",)

        for kw in expr.keywords:
            if kw.arg == "allow_origins":
                allow_origins = self._extract_string_list(kw.value)
            elif kw.arg == "allow_methods":
                allow_methods = self._extract_string_list(kw.value)
            elif kw.arg == "allow_headers":
                allow_headers = self._extract_string_list(kw.value)
            elif kw.arg == "allow_credentials":
                continue
            else:
                raise UnsupportedSyntaxError(
                    f"Unsupported CORSMiddleware option '{kw.arg}'.",
                    self._loc(kw),
                )

        self._cors = CorsConfig(
            allow_origins=allow_origins,
            allow_methods=allow_methods,
            allow_headers=allow_headers,
        )
        return True

    def _extract_string_list(self, node: ast.expr) -> tuple[str, ...]:
        """Extract a list of string literals from a middleware keyword argument."""
        if not isinstance(node, ast.List):
            raise TypeCheckError(
                "Middleware option must be a list of string literals.",
                self._loc(node),
            )
        values: list[str] = []
        for element in node.elts:
            if not isinstance(element, ast.Constant) or not isinstance(element.value, str):
                raise TypeCheckError(
                    "Middleware list items must be string literals.",
                    self._loc(element),
                )
            values.append(element.value)
        return tuple(values)

    def _try_parse_trait(self, node: ast.ClassDef) -> TraitIR | None:
        """Parse ABC or Protocol classes with @abstractmethod into Rust TraitIR."""
        base_names = [self._extract_base_name(base) for base in node.bases]
        if "ABC" not in base_names and "Protocol" not in base_names:
            return None

        methods: list[FunctionIR] = []
        for stmt in node.body:
            if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            clean_args = [a for a in stmt.args.args if a.arg not in {"self", "cls"}]
            ret_type = (
                self._parse_type(stmt.returns)
                if stmt.returns is not None
                else PrimitiveType(PrimitiveKind.NONE)
            )
            params: list[ParamIR] = []
            for arg in clean_args:
                if arg.annotation is None:
                    raise TypeCheckError(
                        f"Abstract method '{stmt.name}' parameter '{arg.arg}' requires a type.",
                        self._loc(arg),
                    )
                params.append(
                    ParamIR(
                        name=arg.arg,
                        py_type=self._parse_type(arg.annotation),
                        location=self._loc(arg),
                    )
                )
            methods.append(
                FunctionIR(
                    name=stmt.name,
                    params=tuple(params),
                    return_type=ret_type,
                    body=(),
                    is_async=isinstance(stmt, ast.AsyncFunctionDef),
                    location=self._loc(stmt),
                )
            )
        return TraitIR(name=node.name, methods=tuple(methods), location=self._loc(node))

    def _try_parse_django_command(self, node: ast.ClassDef) -> FunctionIR | None:
        """Parse Django management BaseCommand.handle(...) into a standalone Rust function."""
        base_names = [self._extract_base_name(base) for base in node.bases]
        if "BaseCommand" not in base_names:
            return None
        for stmt in node.body:
            if isinstance(stmt, ast.FunctionDef) and stmt.name == "handle":
                clean_args = [a for a in stmt.args.args if a.arg != "self"]
                stripped = ast.FunctionDef(
                    name=f"{node.name.lower()}_handle",
                    args=ast.arguments(
                        posonlyargs=[],
                        args=clean_args,
                        kwonlyargs=[],
                        kw_defaults=[],
                        defaults=[],
                    ),
                    body=stmt.body,
                    decorator_list=[],
                    returns=stmt.returns or ast.Constant(value=None),
                    type_comment=None,
                    type_params=[],
                )
                ast.copy_location(stripped, stmt)
                return self._parse_function(stripped)
        return None

    def _try_parse_enum(self, node: ast.ClassDef) -> EnumIR | None:
        """Parse a Python Enum or StrEnum class if present among its bases."""
        base_names = [base.id for base in node.bases if isinstance(base, ast.Name)]
        if "Enum" not in base_names and "StrEnum" not in base_names:
            return None

        variants: list[EnumVariantIR] = []
        for stmt in node.body:
            if self._is_docstring_stmt(stmt) or isinstance(stmt, ast.Pass):
                continue
            if (
                isinstance(stmt, ast.Assign)
                and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Name)
                and isinstance(stmt.value, ast.Constant)
                and isinstance(stmt.value.value, (str, int))
                and not isinstance(stmt.value.value, bool)
            ):
                variants.append(EnumVariantIR(name=stmt.targets[0].id, value=stmt.value.value))
                continue
            raise UnsupportedSyntaxError(
                f"Enum '{node.name}' variants must be string or int literal assignments.",
                self._loc(stmt),
            )

        return EnumIR(name=node.name, variants=tuple(variants), location=self._loc(node))

    def _parse_model(self, node: ast.ClassDef) -> ModelIR:
        """Parse BaseModel, BaseSettings, DRF Serializer, @dataclass, or typed OOP class."""
        base_names = [self._extract_base_name(base) for base in node.bases]
        base_names = [b for b in base_names if b]
        is_dataclass = any(
            (isinstance(d, ast.Name) and d.id == "dataclass")
            or (
                isinstance(d, ast.Call)
                and isinstance(d.func, ast.Name)
                and d.func.id == "dataclass"
            )
            for d in node.decorator_list
        )
        has_methods = any(isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef)) for s in node.body)

        if not base_names and not is_dataclass and not has_methods:
            raise TypeCheckError(
                f"Class '{node.name}' must inherit from Pydantic 'BaseModel', "
                "'BaseSettings', DRF 'Serializer', use @dataclass, or define typed methods.",
                self._loc(node),
            )
        if "object" in base_names:
            raise TypeCheckError(
                f"Class '{node.name}' cannot inherit directly from 'object'.",
                self._loc(node),
            )

        is_settings = "BaseSettings" in base_names
        is_django_model = "Model" in base_names
        is_drf_serializer = (
            "Serializer" in base_names or "ModelSerializer" in base_names or is_django_model
        )
        custom_bases = tuple(
            base
            for base in base_names
            if base not in {"BaseModel", "BaseSettings", "Serializer", "ModelSerializer", "Model"}
        )

        db_table: str | None = f"{node.name.lower()}s" if is_django_model else None
        fields: list[FieldIR] = []
        validators: list[FieldValidatorIR] = []
        computed_methods: list[SerializerMethodIR] = []
        methods: list[FunctionIR] = []
        method_field_names: set[str] = set()
        for stmt in node.body:
            if self._is_docstring_stmt(stmt) or isinstance(stmt, ast.Pass):
                continue
            if is_drf_serializer and isinstance(stmt, ast.ClassDef) and stmt.name == "Meta":
                for meta_stmt in stmt.body:
                    if (
                        isinstance(meta_stmt, ast.Assign)
                        and len(meta_stmt.targets) == 1
                        and isinstance(meta_stmt.targets[0], ast.Name)
                        and meta_stmt.targets[0].id == "db_table"
                        and isinstance(meta_stmt.value, ast.Constant)
                        and isinstance(meta_stmt.value.value, str)
                    ):
                        db_table = meta_stmt.value.value
                continue
            if isinstance(stmt, ast.AnnAssign):
                fields.append(self._parse_model_field(stmt))
                continue
            if is_drf_serializer and isinstance(stmt, ast.Assign):
                if self._is_serializer_method_field(stmt):
                    assert isinstance(stmt.targets[0], ast.Name)
                    method_field_names.add(stmt.targets[0].id)
                    continue
                drf_field = self._try_parse_drf_serializer_field(stmt)
                if drf_field is not None:
                    fields.append(drf_field)
                    continue
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if (
                    is_drf_serializer
                    and isinstance(stmt, ast.FunctionDef)
                    and stmt.name.startswith("get_")
                ):
                    target_field = stmt.name[4:]
                    if target_field in method_field_names:
                        clean_args = [a for a in stmt.args.args if a.arg != "self"]
                        stripped_m = ast.FunctionDef(
                            name=stmt.name,
                            args=ast.arguments(
                                posonlyargs=[],
                                args=clean_args,
                                kwonlyargs=[],
                                kw_defaults=[],
                                defaults=[],
                            ),
                            body=stmt.body,
                            decorator_list=[],
                            returns=stmt.returns,
                            type_comment=None,
                            type_params=[],
                        )
                        ast.copy_location(stripped_m, stmt)
                        computed_methods.append(
                            SerializerMethodIR(
                                field_name=target_field,
                                func=self._parse_function(stripped_m),
                            )
                        )
                        continue
                if isinstance(stmt, ast.FunctionDef):
                    validator = self._try_parse_field_validator(stmt)
                    if validator is not None:
                        validators.append(validator)
                        continue
                decorator_kind = "method"
                for dec in stmt.decorator_list:
                    if isinstance(dec, ast.Name) and dec.id in {
                        "property",
                        "staticmethod",
                        "classmethod",
                    }:
                        decorator_kind = dec.id
                clean_args = [a for a in stmt.args.args if a.arg not in {"self", "cls"}]
                stripped_method = (
                    ast.AsyncFunctionDef(
                        name=stmt.name,
                        args=ast.arguments(
                            posonlyargs=[],
                            args=clean_args,
                            kwonlyargs=stmt.args.kwonlyargs,
                            kw_defaults=stmt.args.kw_defaults,
                            defaults=stmt.args.defaults,
                        ),
                        body=stmt.body,
                        decorator_list=[],
                        returns=stmt.returns,
                        type_comment=None,
                        type_params=[],
                    )
                    if isinstance(stmt, ast.AsyncFunctionDef)
                    else ast.FunctionDef(
                        name=stmt.name,
                        args=ast.arguments(
                            posonlyargs=[],
                            args=clean_args,
                            kwonlyargs=stmt.args.kwonlyargs,
                            kw_defaults=stmt.args.kw_defaults,
                            defaults=stmt.args.defaults,
                        ),
                        body=stmt.body,
                        decorator_list=[],
                        returns=stmt.returns,
                        type_comment=None,
                        type_params=[],
                    )
                )
                ast.copy_location(stripped_method, stmt)
                parsed_m = self._parse_function(stripped_method)
                methods.append(
                    FunctionIR(
                        name=parsed_m.name,
                        params=parsed_m.params,
                        return_type=parsed_m.return_type,
                        body=parsed_m.body,
                        is_async=parsed_m.is_async,
                        decorator_kind=decorator_kind,
                        location=parsed_m.location,
                    )
                )
                continue
            if isinstance(stmt, ast.Assign):
                raise TypeCheckError(
                    f"Model '{node.name}' contains an untyped attribute. "
                    "All model fields must have explicit type annotations.",
                    self._loc(stmt),
                )
            raise UnsupportedSyntaxError(
                f"Unsupported statement '{type(stmt).__name__}' inside model '{node.name}'.",
                self._loc(stmt),
            )

        return ModelIR(
            name=node.name,
            fields=tuple(fields),
            validators=tuple(validators),
            computed_methods=tuple(computed_methods),
            methods=tuple(methods),
            is_settings=is_settings,
            is_dataclass=is_dataclass,
            db_table=db_table,
            base_models=custom_bases,
            location=self._loc(node),
        )

    def _is_serializer_method_field(self, node: ast.Assign) -> bool:
        """Return True when assignment declares a DRF SerializerMethodField."""
        return (
            len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Call)
            and self._extract_base_name(node.value.func) == "SerializerMethodField"
        )

    def _try_parse_drf_serializer_field(self, node: ast.Assign) -> FieldIR | None:
        """Parse DRF field declarations such as name = serializers.CharField(min_length=2)."""
        if (
            len(node.targets) != 1
            or not isinstance(node.targets[0], ast.Name)
            or not isinstance(node.value, ast.Call)
        ):
            return None

        field_cls = self._extract_base_name(node.value.func)
        mapped_type_name = DRF_FIELD_TYPE_MAP.get(field_cls)
        if mapped_type_name is None:
            return None

        py_type: PyType = PrimitiveType(PRIMITIVE_TYPE_MAP[mapped_type_name])
        is_optional = False
        default_expr: ExprIR | None = None
        min_length: int | None = None
        max_length: int | None = None
        ge: int | float | None = None
        le: int | float | None = None

        for kw in node.value.keywords:
            if kw.arg in {"required", "allow_null", "null", "blank"}:
                if (
                    kw.arg == "required"
                    and isinstance(kw.value, ast.Constant)
                    and kw.value.value is False
                ) or (
                    kw.arg in {"allow_null", "null"}
                    and isinstance(kw.value, ast.Constant)
                    and kw.value.value is True
                ):
                    is_optional = True
            elif kw.arg == "default":
                default_expr = self._parse_expr(kw.value)
            elif kw.arg == "min_length":
                min_length = self._extract_int(kw.value)
            elif kw.arg == "max_length":
                max_length = self._extract_int(kw.value)
            elif kw.arg == "min_value":
                ge = self._extract_number(kw.value)
            elif kw.arg == "max_value":
                le = self._extract_number(kw.value)

        if is_optional:
            py_type = OptionalType(inner=py_type)
            if default_expr is None:
                default_expr = LiteralExpr(value=None)

        return FieldIR(
            name=node.targets[0].id,
            py_type=py_type,
            default=default_expr,
            constraints=FieldConstraints(
                ge=ge,
                le=le,
                min_length=min_length,
                max_length=max_length,
            ),
            location=self._loc(node),
        )

    def _try_parse_field_validator(self, node: ast.FunctionDef) -> FieldValidatorIR | None:
        """Parse Pydantic @field_validator('field') method inside a BaseModel."""
        for decorator in node.decorator_list:
            if (
                isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Name)
                and decorator.func.id == "field_validator"
                and decorator.args
                and isinstance(decorator.args[0], ast.Constant)
                and isinstance(decorator.args[0].value, str)
            ):
                field_name = decorator.args[0].value
                clean_args = [arg for arg in node.args.args if arg.arg != "cls"]
                stripped = ast.FunctionDef(
                    name=node.name,
                    args=ast.arguments(
                        posonlyargs=[],
                        args=clean_args,
                        kwonlyargs=[],
                        kw_defaults=[],
                        defaults=[],
                    ),
                    body=node.body,
                    decorator_list=[],
                    returns=node.returns,
                    type_comment=None,
                    type_params=[],
                )
                ast.copy_location(stripped, node)
                func = self._parse_function(stripped)
                return FieldValidatorIR(field_name=field_name, func=func)
        return None

    def _parse_model_field(self, node: ast.AnnAssign) -> FieldIR:
        """Parse an annotated field inside a Pydantic BaseModel."""
        if not isinstance(node.target, ast.Name):
            raise UnsupportedSyntaxError(
                "Model field target must be a simple name.",
                self._loc(node),
            )

        py_type = self._parse_type(node.annotation)
        default_expr: ExprIR | None = None
        constraints = FieldConstraints()

        if node.value is not None:
            if (
                isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name)
                and node.value.func.id == "Field"
            ):
                default_expr, constraints = self._parse_field_call(node.value)
            else:
                default_expr = self._parse_expr(node.value)

        return FieldIR(
            name=node.target.id,
            py_type=py_type,
            default=default_expr,
            constraints=constraints,
            location=self._loc(node),
        )

    def _parse_field_call(self, call: ast.Call) -> tuple[ExprIR | None, FieldConstraints]:
        """Extract default value and validation constraints from Pydantic Field(...)."""
        default_expr: ExprIR | None = None
        if call.args:
            first_arg = call.args[0]
            if not (isinstance(first_arg, ast.Constant) and first_arg.value is Ellipsis):
                default_expr = self._parse_expr(first_arg)

        gt: int | float | None = None
        ge: int | float | None = None
        lt: int | float | None = None
        le: int | float | None = None
        min_length: int | None = None
        max_length: int | None = None
        pattern: str | None = None

        for kw in call.keywords:
            if kw.arg == "default":
                if not (isinstance(kw.value, ast.Constant) and kw.value.value is Ellipsis):
                    default_expr = self._parse_expr(kw.value)
            elif kw.arg == "gt":
                gt = self._extract_number(kw.value)
            elif kw.arg == "ge":
                ge = self._extract_number(kw.value)
            elif kw.arg == "lt":
                lt = self._extract_number(kw.value)
            elif kw.arg == "le":
                le = self._extract_number(kw.value)
            elif kw.arg == "min_length":
                min_length = self._extract_int(kw.value)
            elif kw.arg == "max_length":
                max_length = self._extract_int(kw.value)
            elif kw.arg == "pattern":
                if not isinstance(kw.value, ast.Constant) or not isinstance(kw.value.value, str):
                    raise TypeCheckError(
                        "Field 'pattern' constraint must be a string literal.",
                        self._loc(kw),
                    )
                pattern = kw.value.value
            elif kw.arg in {"description", "title", "examples"}:
                continue
            else:
                raise UnsupportedSyntaxError(
                    f"Unsupported Pydantic Field constraint '{kw.arg}'.",
                    self._loc(kw),
                )

        return default_expr, FieldConstraints(
            gt=gt,
            ge=ge,
            lt=lt,
            le=le,
            min_length=min_length,
            max_length=max_length,
            pattern=pattern,
        )

    def _extract_number(self, node: ast.expr) -> int | float:
        """Extract a numeric literal from an AST expression."""
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, (int, float))
            and not isinstance(node.value, bool)
        ):
            return node.value
        if (
            isinstance(node, ast.UnaryOp)
            and isinstance(node.op, ast.USub)
            and isinstance(node.operand, ast.Constant)
            and isinstance(node.operand.value, (int, float))
            and not isinstance(node.operand.value, bool)
        ):
            return -node.operand.value
        raise TypeCheckError("Field numeric constraint must be a numeric literal.", self._loc(node))

    def _extract_int(self, node: ast.expr) -> int:
        """Extract an integer literal from an AST expression."""
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, int)
            and not isinstance(node.value, bool)
        ):
            return node.value
        raise TypeCheckError("Field length constraint must be an integer literal.", self._loc(node))

    def _try_parse_route(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> RouteIR | None:
        """Parse a FastAPI app or APIRouter route decorator if present."""
        effective_decorators = [
            dec
            for dec in node.decorator_list
            if not (
                isinstance(dec, ast.Call)
                and isinstance(dec.func, ast.Name)
                and dec.func.id == "extend_schema"
            )
        ]
        if not effective_decorators:
            return None

        if len(effective_decorators) > 1:
            raise UnsupportedSyntaxError(
                f"Multiple decorators on '{node.name}' are not supported in PyCast.",
                self._loc(node),
            )

        decorator = effective_decorators[0]
        if (
            not isinstance(decorator, ast.Call)
            or not isinstance(decorator.func, ast.Attribute)
            or not isinstance(decorator.func.value, ast.Name)
        ):
            raise UnsupportedSyntaxError(
                f"Unsupported decorator on '{node.name}'. "
                "Only FastAPI/APIRouter route decorators are supported.",
                self._loc(decorator),
            )

        owner_var = decorator.func.value.id
        is_app = self._app_var is not None and owner_var == self._app_var
        is_router = owner_var in self._router_prefixes
        if not is_app and not is_router:
            raise UnsupportedSyntaxError(
                f"Decorator '{owner_var}.{decorator.func.attr}' "
                "does not match FastAPI app or APIRouter.",
                self._loc(decorator),
            )

        method_name = decorator.func.attr.lower()
        try:
            http_method = HttpMethod(method_name)
        except ValueError as exc:
            raise UnsupportedSyntaxError(
                f"Unsupported FastAPI HTTP method '{method_name}'.",
                self._loc(decorator),
            ) from exc

        if (
            not decorator.args
            or not isinstance(decorator.args[0], ast.Constant)
            or not isinstance(decorator.args[0].value, str)
        ):
            raise TypeCheckError(
                f"Route decorator on '{node.name}' must specify a string path literal.",
                self._loc(decorator),
            )

        path = decorator.args[0].value
        status_code = 200
        for kw in decorator.keywords:
            if kw.arg == "status_code":
                status_code = self._extract_int(kw.value)

        handler = self._parse_function(node)
        return RouteIR(
            method=http_method,
            path=path,
            handler=handler,
            status_code=status_code,
            router_var=owner_var if is_router else None,
            location=self._loc(node),
        )

    def _parse_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> FunctionIR:
        """Parse a strictly typed function definition into a FunctionIR."""
        if node.args.vararg or node.args.kwarg:
            raise UnsupportedSyntaxError(
                f"Function '{node.name}' cannot use *args or **kwargs.",
                self._loc(node),
            )

        if node.returns is None:
            if self._infer_types:
                return_type: PyType = PrimitiveType(PrimitiveKind.NONE)
            else:
                raise TypeCheckError(
                    f"Function '{node.name}' is missing a return type annotation.",
                    self._loc(node),
                )
        else:
            return_type = self._parse_type(node.returns)
        params = self._parse_params(node)
        declared_vars = {param.name for param in params}
        body = self._parse_block(node.body, declared_vars)

        return FunctionIR(
            name=node.name,
            params=tuple(params),
            return_type=return_type,
            body=tuple(body),
            is_async=isinstance(node, ast.AsyncFunctionDef),
            location=self._loc(node),
        )

    def _parse_params(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ParamIR]:
        """Parse positional and keyword-only function parameters enforcing type annotations."""
        args = node.args.args
        defaults = node.args.defaults
        default_offset = len(args) - len(defaults)
        params: list[ParamIR] = []

        all_pairs: list[tuple[ast.arg, ast.expr | None]] = []
        for index, arg in enumerate(args):
            d_node = defaults[index - default_offset] if index >= default_offset else None
            all_pairs.append((arg, d_node))
        for kw_arg, kw_def in zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True):
            all_pairs.append((kw_arg, kw_def))

        for arg, default_node in all_pairs:
            if arg.annotation is None:
                raise TypeCheckError(
                    f"Parameter '{arg.arg}' in function '{node.name}' "
                    "is missing a type annotation.",
                    self._loc(arg),
                )
            py_type = self._parse_type(arg.annotation)
            default_expr: ExprIR | None = None
            depends_on: str | None = None
            is_header = False
            header_alias: str | None = None
            is_cookie = False
            cookie_alias: str | None = None

            if default_node is not None:
                depends_on = self._try_extract_depends(default_node)
                if depends_on is None:
                    header_info = self._try_extract_header_or_cookie(default_node, "Header")
                    cookie_info = self._try_extract_header_or_cookie(default_node, "Cookie")
                    if header_info is not None:
                        is_header = True
                        default_expr, header_alias = header_info
                    elif cookie_info is not None:
                        is_cookie = True
                        default_expr, cookie_alias = cookie_info
                    else:
                        default_expr = self._parse_expr(default_node)
            params.append(
                ParamIR(
                    name=arg.arg,
                    py_type=py_type,
                    default=default_expr,
                    depends_on=depends_on,
                    header_alias=header_alias,
                    is_header=is_header,
                    cookie_alias=cookie_alias,
                    is_cookie=is_cookie,
                    location=self._loc(arg),
                )
            )
        return params

    def _try_extract_depends(self, node: ast.expr) -> str | None:
        """Extract provider function name from FastAPI Depends(provider)."""
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "Depends"
        ):
            if len(node.args) != 1 or not isinstance(node.args[0], ast.Name):
                raise TypeCheckError(
                    "Depends(...) requires a single function name argument.",
                    self._loc(node),
                )
            return node.args[0].id
        return None

    def _try_extract_header_or_cookie(
        self,
        node: ast.expr,
        marker: str,
    ) -> tuple[ExprIR | None, str | None] | None:
        """Extract default value and optional alias from FastAPI Header(...) or Cookie(...)."""
        if (
            not isinstance(node, ast.Call)
            or not isinstance(node.func, ast.Name)
            or node.func.id != marker
        ):
            return None

        default_expr: ExprIR | None = None
        alias: str | None = None

        if node.args:
            first_arg = node.args[0]
            if not (isinstance(first_arg, ast.Constant) and first_arg.value is Ellipsis):
                default_expr = self._parse_expr(first_arg)

        for kw in node.keywords:
            if kw.arg == "default":
                if not (isinstance(kw.value, ast.Constant) and kw.value.value is Ellipsis):
                    default_expr = self._parse_expr(kw.value)
            elif kw.arg == "alias":
                if not isinstance(kw.value, ast.Constant) or not isinstance(kw.value.value, str):
                    raise TypeCheckError(f"{marker} alias must be a string literal.", self._loc(kw))
                alias = kw.value.value

        return default_expr, alias

    def _parse_block(self, stmts: list[ast.stmt], declared_vars: set[str]) -> list[StatementIR]:
        """Parse a sequence of statements tracking declared local variables."""
        parsed: list[StatementIR] = []
        for stmt in stmts:
            if self._is_docstring_stmt(stmt) or isinstance(stmt, ast.Pass):
                continue
            parsed.append(self._parse_stmt(stmt, declared_vars))
        return parsed

    def _parse_stmt(self, node: ast.stmt, declared_vars: set[str]) -> StatementIR:
        """Parse a single Python statement into a StatementIR."""
        if isinstance(node, ast.AnnAssign):
            return self._parse_ann_assign(node, declared_vars)
        if isinstance(node, ast.Assign):
            return self._parse_assign(node, declared_vars)
        if isinstance(node, ast.AugAssign):
            return self._parse_aug_assign(node, declared_vars)
        if isinstance(node, ast.Return):
            value = self._parse_expr(node.value) if node.value is not None else None
            return ReturnStmt(value=value, location=self._loc(node))
        if isinstance(node, ast.Raise):
            return self._parse_raise(node)
        if isinstance(node, ast.If):
            return self._parse_if(node, declared_vars)
        if isinstance(node, ast.Match):
            return self._parse_match(node, declared_vars)
        if isinstance(node, ast.Try):
            return self._parse_try(node, declared_vars)
        if isinstance(node, (ast.With, ast.AsyncWith)):
            return self._parse_with(node, declared_vars)
        if isinstance(node, ast.While):
            return WhileStmt(
                condition=self._parse_expr(node.test),
                body=tuple(self._parse_block(node.body, set(declared_vars))),
            )
        if isinstance(node, ast.For):
            return self._parse_for(node, declared_vars)
        if isinstance(node, ast.Expr):
            return ExprStmt(expr=self._parse_expr(node.value))

        raise UnsupportedSyntaxError(
            f"Unsupported statement '{type(node).__name__}'.",
            self._loc(node),
        )

    def _parse_try(self, node: ast.Try, declared_vars: set[str]) -> TryExceptStmt:
        """Parse try/except block with optional typed exception capture."""
        if not node.handlers:
            raise UnsupportedSyntaxError("try block must have an except handler.", self._loc(node))
        handler = node.handlers[0]
        exc_type = self._extract_base_name(handler.type) if handler.type is not None else None
        exc_var = handler.name
        exc_scope = set(declared_vars)
        if exc_var is not None:
            exc_scope.add(exc_var)
        try_body = tuple(self._parse_block(node.body, set(declared_vars)))
        except_body = tuple(self._parse_block(handler.body, exc_scope))
        return TryExceptStmt(
            try_body=try_body,
            except_body=except_body,
            exception_type=exc_type or None,
            exception_var=exc_var,
        )

    def _parse_with(
        self,
        node: ast.With | ast.AsyncWith,
        declared_vars: set[str],
    ) -> WithStmt:
        """Parse 'with transaction.atomic():' or generic RAII context manager block."""
        item = node.items[0]
        is_atomic = (
            isinstance(item.context_expr, ast.Call)
            and isinstance(item.context_expr.func, ast.Attribute)
            and item.context_expr.func.attr == "atomic"
        )
        if is_atomic:
            self._uses_database = True
        target_var: str | None = None
        inner_vars = set(declared_vars)
        if isinstance(item.optional_vars, ast.Name):
            target_var = item.optional_vars.id
            inner_vars.add(target_var)
        ctx_expr = (
            LiteralExpr(value=None) if is_atomic else self._parse_expr(item.context_expr)
        )
        body = tuple(self._parse_block(node.body, inner_vars))
        return WithStmt(
            context_expr=ctx_expr,
            body=body,
            target_var=target_var,
            is_atomic_tx=is_atomic,
        )

    def _parse_match(self, node: ast.Match, declared_vars: set[str]) -> MatchStmt:
        """Parse Python 3.10+ match/case statements into MatchStmt IR."""
        subject = self._parse_expr(node.subject)
        cases: list[MatchCaseIR] = []
        for case in node.cases:
            pattern = self._parse_match_pattern(case.pattern)
            body = tuple(self._parse_block(case.body, set(declared_vars)))
            cases.append(MatchCaseIR(pattern=pattern, body=body))
        return MatchStmt(subject=subject, cases=tuple(cases))

    def _parse_match_pattern(self, pattern: ast.pattern) -> ExprIR | None:
        """Parse a literal, enum attribute, or wildcard '_' match pattern."""
        if isinstance(pattern, ast.MatchAs) and pattern.name is None and pattern.pattern is None:
            return None
        if isinstance(pattern, ast.MatchValue):
            return self._parse_expr(pattern.value)
        if isinstance(pattern, ast.MatchSingleton):
            return LiteralExpr(value=pattern.value)
        raise UnsupportedSyntaxError(
            f"Unsupported match pattern '{type(pattern).__name__}'.",
            self._loc(pattern),
        )

    def _parse_ann_assign(self, node: ast.AnnAssign, declared_vars: set[str]) -> VarDeclStmt:
        """Parse an annotated local variable declaration."""
        if not isinstance(node.target, ast.Name):
            raise UnsupportedSyntaxError(
                "Assignment target must be a variable name.",
                self._loc(node),
            )
        if node.value is None:
            raise TypeCheckError(
                f"Variable '{node.target.id}' must be initialized when declared.",
                self._loc(node),
            )
        py_type = self._parse_type(node.annotation)
        value = self._parse_expr(node.value)
        declared_vars.add(node.target.id)
        return VarDeclStmt(
            name=node.target.id,
            py_type=py_type,
            value=value,
            location=self._loc(node),
        )

    def _parse_assign(self, node: ast.Assign, declared_vars: set[str]) -> StatementIR:
        """Allow reassignment to declared vars, or infer type when infer_types is enabled."""
        if len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name):
            raise UnsupportedSyntaxError(
                "Only single-variable assignment is supported.",
                self._loc(node),
            )
        var_name = node.targets[0].id
        value = self._parse_expr(node.value)
        if var_name not in declared_vars:
            if self._infer_types:
                inferred = self._quick_infer_type(value)
                declared_vars.add(var_name)
                return VarDeclStmt(
                    name=var_name,
                    py_type=inferred,
                    value=value,
                    location=self._loc(node),
                )
            raise TypeCheckError(
                f"Variable '{var_name}' must have an explicit type annotation on first assignment "
                f"(e.g. '{var_name}: int = ...').",
                self._loc(node),
            )
        return AssignStmt(
            name=var_name,
            value=value,
            location=self._loc(node),
        )

    @staticmethod
    def _quick_infer_type(expr: ExprIR) -> PyType:
        """Infer a concrete PyType from literal or constructor expressions in --infer-types mode."""
        if isinstance(expr, LiteralExpr):
            if isinstance(expr.value, bool):
                return PrimitiveType(PrimitiveKind.BOOL)
            if isinstance(expr.value, int):
                return PrimitiveType(PrimitiveKind.INT)
            if isinstance(expr.value, float):
                return PrimitiveType(PrimitiveKind.FLOAT)
            if isinstance(expr.value, str):
                return PrimitiveType(PrimitiveKind.STR)
        if isinstance(expr, FStringExpr):
            return PrimitiveType(PrimitiveKind.STR)
        if isinstance(expr, CallExpr):
            return ModelRefType(name=expr.callee)
        return PrimitiveType(PrimitiveKind.STR)

    def _parse_aug_assign(self, node: ast.AugAssign, declared_vars: set[str]) -> AugAssignStmt:
        """Parse augmented assignment such as count += 1."""
        if not isinstance(node.target, ast.Name):
            raise UnsupportedSyntaxError(
                "Augmented assignment target must be a variable.",
                self._loc(node),
            )
        if node.target.id not in declared_vars:
            raise TypeCheckError(
                f"Variable '{node.target.id}' is not declared before augmented assignment.",
                self._loc(node),
            )
        operator = BINARY_OP_MAP.get(type(node.op))
        if operator is None or operator == "//":
            raise UnsupportedSyntaxError(
                f"Unsupported augmented operator '{type(node.op).__name__}'.",
                self._loc(node),
            )
        return AugAssignStmt(
            name=node.target.id,
            operator=operator,
            value=self._parse_expr(node.value),
            location=self._loc(node),
        )

    def _parse_raise(self, node: ast.Raise) -> RaiseHttpExceptionStmt:
        """Parse FastAPI HTTPException and DRF APIException/NotFound/ValidationError raises."""
        exc = node.exc
        if isinstance(exc, ast.Call) and isinstance(exc.func, ast.Name):
            drf_status = DRF_EXCEPTION_STATUS.get(exc.func.id)
            if drf_status is not None:
                detail_expr: ExprIR = (
                    self._parse_expr(exc.args[0])
                    if exc.args
                    else LiteralExpr(value=exc.func.id)
                )
                return RaiseHttpExceptionStmt(
                    status_code=drf_status,
                    detail=detail_expr,
                    location=self._loc(node),
                )

        if (
            not isinstance(exc, ast.Call)
            or not isinstance(exc.func, ast.Name)
            or exc.func.id != "HTTPException"
        ):
            raise UnsupportedSyntaxError(
                "Only HTTPException or DRF APIException subclasses are supported in 'raise'.",
                self._loc(node),
            )

        status_code: int | None = None
        detail: ExprIR | None = None

        if len(exc.args) >= 1:
            status_code = self._extract_int(exc.args[0])
        if len(exc.args) >= 2:
            detail = self._parse_expr(exc.args[1])

        for kw in exc.keywords:
            if kw.arg == "status_code":
                status_code = self._extract_int(kw.value)
            elif kw.arg == "detail":
                detail = self._parse_expr(kw.value)

        if status_code is None:
            raise TypeCheckError(
                "HTTPException requires an integer 'status_code'.",
                self._loc(node),
            )
        if detail is None:
            detail = LiteralExpr(value="HTTP error")

        return RaiseHttpExceptionStmt(
            status_code=status_code,
            detail=detail,
            location=self._loc(node),
        )

    def _parse_if(self, node: ast.If, declared_vars: set[str]) -> IfStmt:
        """Parse an if/elif/else statement."""
        condition = self._parse_expr(node.test)
        then_body = self._parse_block(node.body, set(declared_vars))
        else_body = self._parse_block(node.orelse, set(declared_vars))
        return IfStmt(
            condition=condition,
            then_body=tuple(then_body),
            else_body=tuple(else_body),
        )

    def _parse_for(self, node: ast.For, declared_vars: set[str]) -> StatementIR:
        """Parse a for loop over range(...) or a typed collection."""
        if not isinstance(node.target, ast.Name):
            raise UnsupportedSyntaxError(
                "For-loop target must be a single variable.",
                self._loc(node),
            )
        if node.orelse:
            raise UnsupportedSyntaxError("For-else clauses are not supported.", self._loc(node))

        loop_vars = set(declared_vars)
        loop_vars.add(node.target.id)
        body = tuple(self._parse_block(node.body, loop_vars))

        if (
            isinstance(node.iter, ast.Call)
            and isinstance(node.iter.func, ast.Name)
            and node.iter.func.id == "range"
        ):
            if len(node.iter.args) == 1:
                return ForRangeStmt(
                    target=node.target.id,
                    start=LiteralExpr(value=0),
                    stop=self._parse_expr(node.iter.args[0]),
                    body=body,
                )
            if len(node.iter.args) == 2:
                return ForRangeStmt(
                    target=node.target.id,
                    start=self._parse_expr(node.iter.args[0]),
                    stop=self._parse_expr(node.iter.args[1]),
                    body=body,
                )
            raise UnsupportedSyntaxError("range() supports 1 or 2 arguments.", self._loc(node.iter))

        return ForIterStmt(
            target=node.target.id,
            iterable=self._parse_expr(node.iter),
            body=body,
        )

    def _parse_type(self, annotation: ast.expr) -> PyType:
        """Resolve a Python type annotation into a strict PyType."""
        if isinstance(annotation, ast.Constant) and annotation.value is None:
            return PrimitiveType(PrimitiveKind.NONE)

        if isinstance(annotation, ast.Name):
            name = annotation.id
            if name in {"Any", "object"}:
                raise TypeCheckError(
                    f"Dynamic type '{name}' is forbidden in PyCast. "
                    "Use a concrete type or Pydantic model.",
                    self._loc(annotation),
                )
            if name in {"list", "List", "dict", "Dict", "Optional", "Union", "SharedState"}:
                raise TypeCheckError(
                    f"Generic type '{name}' must specify type parameters (e.g. 'list[int]').",
                    self._loc(annotation),
                )
            primitive = PRIMITIVE_TYPE_MAP.get(name)
            if primitive is not None:
                if primitive == PrimitiveKind.DATABASE:
                    self._uses_database = True
                if primitive == PrimitiveKind.UPLOAD_FILE:
                    self._uses_multipart = True
                return PrimitiveType(primitive)
            plugin_rust_type = self._plugins.map_type(name)
            if plugin_rust_type is not None:
                return ExternalType(name=name, rust_type=plugin_rust_type)
            return ModelRefType(name=name)

        if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
            return self._parse_union_type(annotation)

        if isinstance(annotation, ast.Subscript) and isinstance(annotation.value, ast.Name):
            return self._parse_generic_type(annotation.value.id, annotation.slice, annotation)

        raise TypeCheckError(
            f"Unsupported type annotation '{ast.dump(annotation)}'.",
            self._loc(annotation),
        )

    def _parse_union_type(self, node: ast.BinOp) -> PyType:
        """Parse PEP 604 'T | None' as OptionalType or 'A | B' as UnionType."""
        left = self._parse_type(node.left)
        right = self._parse_type(node.right)
        none_type = PrimitiveType(PrimitiveKind.NONE)
        if right == none_type and left != none_type:
            return OptionalType(inner=left)
        if left == none_type and right != none_type:
            return OptionalType(inner=right)
        return UnionType(variants=(left, right))

    def _parse_generic_type(self, name: str, slice_node: ast.expr, node: ast.AST) -> PyType:
        """Parse generic type subscripts such as list[T], dict[K, V], Optional[T]."""
        if name == "Literal":
            elts = slice_node.elts if isinstance(slice_node, ast.Tuple) else [slice_node]
            values: list[str] = []
            for elt in elts:
                if not isinstance(elt, ast.Constant) or not isinstance(elt.value, str):
                    raise TypeCheckError(
                        "Literal[...] currently supports string literal values.",
                        self._loc(elt),
                    )
                values.append(elt.value)
            return LiteralType(values=tuple(values))
        if name == "Optional":
            return OptionalType(inner=self._parse_type(slice_node))
        if name == "SharedState":
            self._uses_shared_state = True
            return SharedStateType(inner=self._parse_type(slice_node))
        if name == "Union":
            if not isinstance(slice_node, ast.Tuple) or len(slice_node.elts) < 2:
                raise TypeCheckError(
                    "Union type requires at least 2 type arguments.",
                    self._loc(node),
                )
            variants = tuple(self._parse_type(el) for el in slice_node.elts)
            none_type = PrimitiveType(PrimitiveKind.NONE)
            if len(variants) == 2 and none_type in variants:
                inner = variants[0] if variants[1] == none_type else variants[1]
                return OptionalType(inner=inner)
            return UnionType(variants=variants)
        if name in {"list", "List"}:
            return ListType(element=self._parse_type(slice_node))
        if name in {"dict", "Dict"}:
            if not isinstance(slice_node, ast.Tuple) or len(slice_node.elts) != 2:
                raise TypeCheckError(
                    "dict type requires exactly 2 type arguments.",
                    self._loc(node),
                )
            return DictType(
                key=self._parse_type(slice_node.elts[0]),
                value=self._parse_type(slice_node.elts[1]),
            )
        raise TypeCheckError(f"Unsupported generic type '{name}'.", self._loc(node))

    def _parse_expr(self, node: ast.expr) -> ExprIR:
        """Parse a Python expression into an ExprIR."""
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float, str, bool)) or node.value is None:
                return LiteralExpr(value=node.value)
            raise UnsupportedSyntaxError(
                f"Unsupported literal type '{type(node.value).__name__}'.",
                self._loc(node),
            )

        if isinstance(node, ast.Name):
            return VarExpr(name=node.id)

        if isinstance(node, ast.BinOp):
            operator = BINARY_OP_MAP.get(type(node.op))
            if operator is None:
                raise UnsupportedSyntaxError(
                    f"Unsupported binary operator '{type(node.op).__name__}'.",
                    self._loc(node),
                )
            return BinaryExpr(
                left=self._parse_expr(node.left),
                operator=operator,
                right=self._parse_expr(node.right),
            )

        if isinstance(node, ast.BoolOp):
            operator = BOOL_OP_MAP[type(node.op)]
            current = self._parse_expr(node.values[0])
            for next_val in node.values[1:]:
                current = BinaryExpr(
                    left=current,
                    operator=operator,
                    right=self._parse_expr(next_val),
                )
            return current

        if isinstance(node, ast.UnaryOp):
            operator = UNARY_OP_MAP.get(type(node.op))
            if operator is None:
                raise UnsupportedSyntaxError(
                    f"Unsupported unary operator '{type(node.op).__name__}'.",
                    self._loc(node),
                )
            return UnaryExpr(operator=operator, operand=self._parse_expr(node.operand))

        if isinstance(node, ast.Compare):
            return self._parse_compare(node)

        if isinstance(node, ast.Attribute):
            if (
                isinstance(node.value, ast.Name)
                and node.value.id == "status"
                and node.attr in DRF_STATUS_CODES
            ):
                return LiteralExpr(value=DRF_STATUS_CODES[node.attr])
            if isinstance(node.value, ast.Name) and node.value.id == "settings":
                self._imported_modules.add("os")
                return CallExpr(
                    callee="os.getenv",
                    positional_args=(LiteralExpr(value=node.attr), LiteralExpr(value="")),
                )
            if isinstance(node.value, ast.Name) and node.value.id == "request":
                if node.attr == "user":
                    return VarExpr(name="__req_user")
                if node.attr == "query_params":
                    return VarExpr(name="__req_query")
                if node.attr == "META":
                    return VarExpr(name="__req_meta")
            return AttributeExpr(target=self._parse_expr(node.value), attribute=node.attr)

        if isinstance(node, ast.Subscript):
            return self._parse_subscript(node)

        if isinstance(node, ast.List):
            return ListLiteralExpr(elements=tuple(self._parse_expr(el) for el in node.elts))

        if isinstance(node, ast.Dict):
            entries: list[tuple[ExprIR, ExprIR]] = []
            for key, val in zip(node.keys, node.values, strict=True):
                if key is None:
                    raise UnsupportedSyntaxError(
                        "Dict unpacking is not supported.",
                        self._loc(node),
                    )
                entries.append((self._parse_expr(key), self._parse_expr(val)))
            return DictLiteralExpr(entries=tuple(entries))

        if isinstance(node, ast.ListComp):
            return self._parse_list_comp(node)

        if isinstance(node, ast.DictComp):
            return self._parse_dict_comp(node)

        if isinstance(node, ast.SetComp):
            gen = node.generators[0]
            if not isinstance(gen.target, ast.Name):
                raise UnsupportedSyntaxError("SetComp target must be a name.", self._loc(gen))
            return SetCompExpr(
                element=self._parse_expr(node.elt),
                target=gen.target.id,
                iterable=self._parse_expr(gen.iter),
                condition=self._parse_expr(gen.ifs[0]) if gen.ifs else None,
            )

        if isinstance(node, ast.GeneratorExp):
            gen = node.generators[0]
            if not isinstance(gen.target, ast.Name):
                raise UnsupportedSyntaxError("GeneratorExp target must be a name.", self._loc(gen))
            return GeneratorExpr(
                element=self._parse_expr(node.elt),
                target=gen.target.id,
                iterable=self._parse_expr(gen.iter),
                condition=self._parse_expr(gen.ifs[0]) if gen.ifs else None,
            )

        if isinstance(node, ast.Lambda):
            return LambdaExpr(
                params=tuple(arg.arg for arg in node.args.args),
                body=self._parse_expr(node.body),
            )

        if isinstance(node, ast.JoinedStr):
            return self._parse_fstring(node)

        if isinstance(node, ast.Call):
            return self._parse_call(node)

        if isinstance(node, ast.Await):
            return self._parse_expr(node.value)

        raise UnsupportedSyntaxError(
            f"Unsupported expression '{type(node).__name__}'.",
            self._loc(node),
        )

    def _parse_subscript(self, node: ast.Subscript) -> ExprIR:
        """Parse indexing (items[0]) and slicing (items[1:3]) expressions."""
        target = self._parse_expr(node.value)
        if isinstance(node.slice, ast.Slice):
            if node.slice.step is not None:
                raise UnsupportedSyntaxError("Slice step is not supported.", self._loc(node))
            start = self._parse_expr(node.slice.lower) if node.slice.lower is not None else None
            stop = self._parse_expr(node.slice.upper) if node.slice.upper is not None else None
            return SliceExpr(target=target, start=start, stop=stop)
        return IndexExpr(target=target, index=self._parse_expr(node.slice))

    def _parse_list_comp(self, node: ast.ListComp) -> ListCompExpr:
        """Parse single-generator list comprehension [expr for x in iter if cond]."""
        if len(node.generators) != 1:
            raise UnsupportedSyntaxError(
                "Only single-generator list comprehensions are supported.",
                self._loc(node),
            )
        gen = node.generators[0]
        if not isinstance(gen.target, ast.Name):
            raise UnsupportedSyntaxError(
                "List comprehension target must be a variable name.",
                self._loc(gen),
            )
        if len(gen.ifs) > 1:
            raise UnsupportedSyntaxError(
                "List comprehension supports at most one 'if' filter.",
                self._loc(gen),
            )
        condition = self._parse_expr(gen.ifs[0]) if gen.ifs else None
        return ListCompExpr(
            element=self._parse_expr(node.elt),
            target=gen.target.id,
            iterable=self._parse_expr(gen.iter),
            condition=condition,
        )

    def _parse_dict_comp(self, node: ast.DictComp) -> DictCompExpr:
        """Parse single-generator dict comprehension {k: v for x in iter if cond}."""
        if len(node.generators) != 1:
            raise UnsupportedSyntaxError(
                "Only single-generator dict comprehensions are supported.",
                self._loc(node),
            )
        gen = node.generators[0]
        if not isinstance(gen.target, ast.Name):
            raise UnsupportedSyntaxError(
                "Dict comprehension target must be a variable name.",
                self._loc(gen),
            )
        condition = self._parse_expr(gen.ifs[0]) if gen.ifs else None
        return DictCompExpr(
            key=self._parse_expr(node.key),
            value=self._parse_expr(node.value),
            target=gen.target.id,
            iterable=self._parse_expr(gen.iter),
            condition=condition,
        )

    def _parse_compare(self, node: ast.Compare) -> ExprIR:
        """Parse comparison expressions including 'is None', 'is not None', and 'in'."""
        if len(node.ops) != 1 or len(node.comparators) != 1:
            raise UnsupportedSyntaxError("Chained comparisons are not supported.", self._loc(node))
        op = node.ops[0]
        left = self._parse_expr(node.left)
        right = self._parse_expr(node.comparators[0])

        if isinstance(op, ast.Is) and isinstance(right, LiteralExpr) and right.value is None:
            return BinaryExpr(left=left, operator="is_none", right=right)
        if isinstance(op, ast.IsNot) and isinstance(right, LiteralExpr) and right.value is None:
            return BinaryExpr(left=left, operator="is_some", right=right)

        mapped = COMPARE_OP_MAP.get(type(op))
        if mapped is None:
            raise UnsupportedSyntaxError(
                f"Unsupported comparison operator '{type(op).__name__}'.",
                self._loc(node),
            )
        return BinaryExpr(left=left, operator=mapped, right=right)

    def _parse_fstring(self, node: ast.JoinedStr) -> FStringExpr:
        """Parse Python f-strings into a Rust format! template and arguments."""
        template_parts: list[str] = []
        args: list[ExprIR] = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                escaped = value.value.replace("{", "{{").replace("}", "}}")
                template_parts.append(escaped)
            elif isinstance(value, ast.FormattedValue):
                template_parts.append("{}")
                args.append(self._parse_expr(value.value))
            else:
                raise UnsupportedSyntaxError("Unsupported f-string component.", self._loc(value))
        return FStringExpr(template="".join(template_parts), args=tuple(args))

    def _parse_call(self, node: ast.Call) -> ExprIR:
        """Parse function, method, httpx, or Pydantic model constructor calls."""
        positional = tuple(self._parse_expr(arg) for arg in node.args)
        keywords: list[tuple[str, ExprIR]] = []
        for kw in node.keywords:
            if kw.arg is None:
                raise UnsupportedSyntaxError(
                    "Keyword unpacking (**kwargs) is not supported.",
                    self._loc(kw),
                )
            keywords.append((kw.arg, self._parse_expr(kw.value)))

        if isinstance(node.func, ast.Name):
            callee = node.func.id
            if callee in FORBIDDEN_DYNAMIC_CALLS:
                raise UnsupportedSyntaxError(
                    f"Dynamic builtin '{callee}()' is forbidden in PyCast.",
                    self._loc(node),
                )
            if (
                callee == "F"
                and len(positional) == 1
                and isinstance(positional[0], LiteralExpr)
                and isinstance(positional[0].value, str)
            ):
                return OrmColumnRefExpr(column=positional[0].value, is_outer_ref=False)
            if (
                callee == "OuterRef"
                and len(positional) == 1
                and isinstance(positional[0], LiteralExpr)
                and isinstance(positional[0].value, str)
            ):
                return OrmColumnRefExpr(column=positional[0].value, is_outer_ref=True)
            if (
                callee == "Subquery"
                and len(positional) == 1
                and isinstance(positional[0], DjangoQuerySetExpr)
            ):
                return OrmSubqueryExpr(queryset=positional[0])
            if callee == "verify_jwt":
                self._uses_jwt = True
            return CallExpr(
                callee=callee,
                positional_args=positional,
                keyword_args=tuple(keywords),
            )

        if isinstance(node.func, ast.Attribute):
            if (
                isinstance(node.func.value, ast.Name)
                and node.func.value.id == "timezone"
                and node.func.attr == "now"
            ):
                self._uses_chrono = True
                return CallExpr(callee="timezone.now")
            queryset = self._try_parse_django_queryset(node)
            if queryset is not None:
                return queryset
            if isinstance(node.func.value, ast.Name) and (
                node.func.value.id == "httpx"
                or node.func.value.id in self._plugins.allowed_modules()
            ):
                if node.func.value.id == "httpx":
                    self._uses_httpx = True
                return CallExpr(
                    callee=f"{node.func.value.id}.{node.func.attr}",
                    positional_args=positional,
                    keyword_args=tuple(keywords),
                )
            if keywords:
                raise UnsupportedSyntaxError(
                    f"Method call '.{node.func.attr}()' does not support keyword arguments.",
                    self._loc(node),
                )
            return MethodCallExpr(
                receiver=self._parse_expr(node.func.value),
                method=node.func.attr,
                args=positional,
            )

        raise UnsupportedSyntaxError("Unsupported call target.", self._loc(node))

    def _try_parse_django_queryset(self, node: ast.Call) -> DjangoQuerySetExpr | None:
        """Parse Django ORM QuerySet chains (filter, get, count, select/prefetch, order_by)."""
        steps: list[tuple[str, list[ast.expr], list[ast.keyword]]] = []
        curr: ast.expr = node
        while isinstance(curr, ast.Call) and isinstance(curr.func, ast.Attribute):
            steps.append((curr.func.attr, curr.args, curr.keywords))
            curr = curr.func.value

        if (
            not isinstance(curr, ast.Attribute)
            or curr.attr != "objects"
            or not isinstance(curr.value, ast.Name)
        ):
            return None

        model_name = curr.value.id
        self._uses_database = True
        operation = "all"
        filters: list[tuple[str, ExprIR]] = []
        excludes: list[tuple[str, ExprIR]] = []
        q_filters: list[OrmFilterExpr] = []
        annotations: list[OrmAnnotationIR] = []
        selected_fields: list[str] = []
        update_fields: list[tuple[str, ExprIR]] = []
        order_by: list[str] = []
        related: list[str] = []
        distinct = False
        select_for_update = False

        for method, args, keywords in reversed(steps):
            if method in {"all", "first", "exists", "count", "delete"}:
                operation = method
            elif method == "distinct":
                distinct = True
            elif method == "select_for_update":
                select_for_update = True
            elif method in {"values", "values_list", "only"}:
                for arg in args:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        selected_fields.append(arg.value)
            elif method in {"create", "update", "update_or_create"}:
                operation = method
                for kw in keywords:
                    if kw.arg is not None:
                        update_fields.append((kw.arg, self._parse_expr(kw.value)))
            elif method == "exclude":
                for kw in keywords:
                    if kw.arg is not None:
                        excludes.append((kw.arg, self._parse_expr(kw.value)))
            elif method == "get":
                operation = "get"
                for arg in args:
                    q_filters.append(self._parse_q_expr(arg))
                for kw in keywords:
                    if kw.arg is not None:
                        filters.append((kw.arg, self._parse_expr(kw.value)))
            elif method == "filter":
                operation = "all"
                for arg in args:
                    q_filters.append(self._parse_q_expr(arg))
                for kw in keywords:
                    if kw.arg is not None:
                        filters.append((kw.arg, self._parse_expr(kw.value)))
            elif method in {"annotate", "aggregate"}:
                if method == "aggregate":
                    operation = "aggregate"
                for kw in keywords:
                    if (
                        kw.arg is not None
                        and isinstance(kw.value, ast.Call)
                        and isinstance(kw.value.func, ast.Name)
                        and kw.value.func.id in {"Count", "Sum", "Avg", "Min", "Max"}
                        and kw.value.args
                        and isinstance(kw.value.args[0], ast.Constant)
                        and isinstance(kw.value.args[0].value, str)
                    ):
                        annotations.append(
                            OrmAnnotationIR(
                                alias=kw.arg,
                                func=kw.value.func.id.upper(),
                                field=kw.value.args[0].value,
                            )
                        )
            elif method == "order_by":
                for arg in args:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        order_by.append(arg.value)
            elif method in {"select_related", "prefetch_related"}:
                for arg in args:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        related.append(arg.value)

        return DjangoQuerySetExpr(
            model_name=model_name,
            operation=operation,
            filters=tuple(filters),
            excludes=tuple(excludes),
            q_filters=tuple(q_filters),
            annotations=tuple(annotations),
            selected_fields=tuple(selected_fields),
            update_fields=tuple(update_fields),
            order_by=tuple(order_by),
            related=tuple(related),
            distinct=distinct,
            select_for_update=select_for_update,
        )

    def _parse_q_expr(self, node: ast.expr) -> OrmFilterExpr:
        """Parse composable Django Q(...) expressions with &, |, and ~ operators."""
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Invert):
            return OrmFilterExpr(kind="not", children=(self._parse_q_expr(node.operand),))
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitAnd):
            return OrmFilterExpr(
                kind="and",
                children=(self._parse_q_expr(node.left), self._parse_q_expr(node.right)),
            )
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            return OrmFilterExpr(
                kind="or",
                children=(self._parse_q_expr(node.left), self._parse_q_expr(node.right)),
            )
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Q":
            leaves: list[OrmFilterExpr] = []
            for kw in node.keywords:
                if kw.arg is not None:
                    field_name, lookup = self._split_django_lookup(kw.arg)
                    leaves.append(
                        OrmFilterExpr(
                            kind="leaf",
                            field=field_name,
                            lookup=lookup,
                            value=self._parse_expr(kw.value),
                        )
                    )
            if len(leaves) == 1:
                return leaves[0]
            return OrmFilterExpr(kind="and", children=tuple(leaves))
        raise UnsupportedSyntaxError("Expected a Django Q(...) filter expression.", self._loc(node))

    @staticmethod
    def _split_django_lookup(raw_key: str) -> tuple[str, str]:
        """Split Django field__lookup syntax into (field, lookup)."""
        known_lookups = {"exact", "gt", "gte", "lt", "lte", "icontains", "contains", "isnull"}
        if "__" in raw_key:
            col, suffix = raw_key.rsplit("__", 1)
            if suffix in known_lookups:
                return col, suffix
        return raw_key, "exact"
