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
    ExprIR,
    ExprStmt,
    FieldConstraints,
    FieldIR,
    ForIterStmt,
    ForRangeStmt,
    FStringExpr,
    FunctionIR,
    HttpMethod,
    IfStmt,
    ListLiteralExpr,
    LiteralExpr,
    ModelIR,
    ModuleIR,
    ParamIR,
    RaiseHttpExceptionStmt,
    ReturnStmt,
    RouteIR,
    StatementIR,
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
)

ALLOWED_IMPORT_MODULES = frozenset(
    {"typing", "pydantic", "pydantic_settings", "fastapi", "__future__"}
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

    def __init__(self, file_path: str, base_dir: Path | None = None) -> None:
        """Initialize parser bound to a source file path and optional project root."""
        self._file_path = file_path
        self._base_dir = base_dir.resolve() if base_dir is not None else None
        self._app_var: str | None = None
        self._local_imports: list[str] = []
        self._cors: CorsConfig | None = None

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
            if isinstance(node, ast.Expr) and self._try_parse_middleware(node.value):
                continue
            if isinstance(node, ast.ClassDef):
                models.append(self._parse_model(node))
                continue
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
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

        return ModuleIR(
            name=module_name,
            app_var=self._app_var,
            models=tuple(models),
            functions=tuple(functions),
            routes=tuple(routes),
            local_imports=tuple(self._local_imports),
            cors=self._cors,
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
        """Ensure only PyCast-supported or local project modules are imported."""
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in ALLOWED_IMPORT_MODULES:
                    continue
                if self._has_local_module(alias.name):
                    self._local_imports.append(alias.name)
                    continue
                raise UnsupportedSyntaxError(
                    f"Unsupported import '{alias.name}'. "
                    "PyCast currently supports typing, pydantic, pydantic_settings, "
                    "fastapi, and local project modules.",
                    self._loc(node),
                )
            return

        full_module = node.module or ""
        root = full_module.split(".")[0]
        if root in ALLOWED_IMPORT_MODULES:
            return
        if full_module and self._has_local_module(full_module):
            self._local_imports.append(full_module)
            return
        raise UnsupportedSyntaxError(
            f"Unsupported import from '{node.module}'. "
            "PyCast currently supports typing, pydantic, pydantic_settings, "
            "fastapi, and local project modules.",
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

    def _parse_top_level_assign(self, node: ast.Assign) -> None:
        """Recognize FastAPI application instantiation at module scope."""
        if (
            len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id == "FastAPI"
        ):
            self._app_var = node.targets[0].id
            return

        raise UnsupportedSyntaxError(
            "Top-level untyped assignment is not allowed. "
            "Only 'app = FastAPI(...)' is supported at module level.",
            self._loc(node),
        )

    def _parse_model(self, node: ast.ClassDef) -> ModelIR:
        """Parse a Pydantic BaseModel or BaseSettings class into a ModelIR."""
        base_names = [base.id for base in node.bases if isinstance(base, ast.Name)]
        is_settings = "BaseSettings" in base_names
        if "BaseModel" not in base_names and not is_settings:
            raise TypeCheckError(
                f"Class '{node.name}' must inherit from Pydantic 'BaseModel' or 'BaseSettings'.",
                self._loc(node),
            )

        fields: list[FieldIR] = []
        for stmt in node.body:
            if self._is_docstring_stmt(stmt) or isinstance(stmt, ast.Pass):
                continue
            if isinstance(stmt, ast.AnnAssign):
                fields.append(self._parse_model_field(stmt))
                continue
            if isinstance(stmt, ast.Assign):
                raise TypeCheckError(
                    f"Model '{node.name}' contains an untyped attribute. "
                    "All Pydantic model fields must have explicit type annotations.",
                    self._loc(stmt),
                )
            raise UnsupportedSyntaxError(
                f"Unsupported statement '{type(stmt).__name__}' inside model '{node.name}'.",
                self._loc(stmt),
            )

        return ModelIR(
            name=node.name,
            fields=tuple(fields),
            is_settings=is_settings,
            location=self._loc(node),
        )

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
        """Parse a FastAPI route decorator if present on a function definition."""
        if not node.decorator_list:
            return None

        if len(node.decorator_list) > 1:
            raise UnsupportedSyntaxError(
                f"Multiple decorators on '{node.name}' are not supported in PyCast MVP.",
                self._loc(node),
            )

        decorator = node.decorator_list[0]
        if (
            not isinstance(decorator, ast.Call)
            or not isinstance(decorator.func, ast.Attribute)
            or not isinstance(decorator.func.value, ast.Name)
        ):
            raise UnsupportedSyntaxError(
                f"Unsupported decorator on '{node.name}'. "
                "Only FastAPI route decorators are supported.",
                self._loc(decorator),
            )

        if self._app_var is None or decorator.func.value.id != self._app_var:
            raise UnsupportedSyntaxError(
                f"Decorator '{decorator.func.value.id}.{decorator.func.attr}' "
                "does not match FastAPI app.",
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
            location=self._loc(node),
        )

    def _parse_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> FunctionIR:
        """Parse a strictly typed function definition into a FunctionIR."""
        if node.args.vararg or node.args.kwarg or node.args.kwonlyargs:
            raise UnsupportedSyntaxError(
                f"Function '{node.name}' cannot use *args, **kwargs, or keyword-only args.",
                self._loc(node),
            )

        if node.returns is None:
            raise TypeCheckError(
                f"Function '{node.name}' is missing a return type annotation.",
                self._loc(node),
            )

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
        """Parse all function parameters enforcing mandatory type annotations."""
        args = node.args.args
        defaults = node.args.defaults
        default_offset = len(args) - len(defaults)
        params: list[ParamIR] = []

        for index, arg in enumerate(args):
            if arg.annotation is None:
                raise TypeCheckError(
                    f"Parameter '{arg.arg}' in function '{node.name}' "
                    "is missing a type annotation.",
                    self._loc(arg),
                )
            py_type = self._parse_type(arg.annotation)
            default_expr: ExprIR | None = None
            depends_on: str | None = None
            if index >= default_offset:
                default_node = defaults[index - default_offset]
                depends_on = self._try_extract_depends(default_node)
                if depends_on is None:
                    default_expr = self._parse_expr(default_node)
            params.append(
                ParamIR(
                    name=arg.arg,
                    py_type=py_type,
                    default=default_expr,
                    depends_on=depends_on,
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
            return ReturnStmt(value=value)
        if isinstance(node, ast.Raise):
            return self._parse_raise(node)
        if isinstance(node, ast.If):
            return self._parse_if(node, declared_vars)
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
        return VarDeclStmt(name=node.target.id, py_type=py_type, value=value)

    def _parse_assign(self, node: ast.Assign, declared_vars: set[str]) -> AssignStmt:
        """Allow reassignment only to already-declared typed variables."""
        if len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name):
            raise UnsupportedSyntaxError(
                "Only single-variable assignment is supported.",
                self._loc(node),
            )
        var_name = node.targets[0].id
        if var_name not in declared_vars:
            raise TypeCheckError(
                f"Variable '{var_name}' must have an explicit type annotation on first assignment "
                f"(e.g. '{var_name}: int = ...').",
                self._loc(node),
            )
        return AssignStmt(name=var_name, value=self._parse_expr(node.value))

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
        )

    def _parse_raise(self, node: ast.Raise) -> RaiseHttpExceptionStmt:
        """Parse FastAPI HTTPException raises."""
        exc = node.exc
        if (
            not isinstance(exc, ast.Call)
            or not isinstance(exc.func, ast.Name)
            or exc.func.id != "HTTPException"
        ):
            raise UnsupportedSyntaxError(
                "Only 'raise HTTPException(status_code=..., detail=...)' is supported.",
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

        return RaiseHttpExceptionStmt(status_code=status_code, detail=detail)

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
            if name in {"list", "List", "dict", "Dict", "Optional"}:
                raise TypeCheckError(
                    f"Generic type '{name}' must specify type parameters (e.g. 'list[int]').",
                    self._loc(annotation),
                )
            primitive = PRIMITIVE_TYPE_MAP.get(name)
            if primitive is not None:
                return PrimitiveType(primitive)
            return ModelRefType(name=name)

        if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
            return self._parse_union_optional(annotation)

        if isinstance(annotation, ast.Subscript) and isinstance(annotation.value, ast.Name):
            return self._parse_generic_type(annotation.value.id, annotation.slice, annotation)

        raise TypeCheckError(
            f"Unsupported type annotation '{ast.dump(annotation)}'.",
            self._loc(annotation),
        )

    def _parse_union_optional(self, node: ast.BinOp) -> OptionalType:
        """Parse PEP 604 'T | None' or 'None | T' union as OptionalType."""
        left = self._parse_type(node.left)
        right = self._parse_type(node.right)
        none_type = PrimitiveType(PrimitiveKind.NONE)
        if right == none_type and left != none_type:
            return OptionalType(inner=left)
        if left == none_type and right != none_type:
            return OptionalType(inner=right)
        raise TypeCheckError(
            "Union types are only supported as Optional ('T | None') in PyCast MVP.",
            self._loc(node),
        )

    def _parse_generic_type(self, name: str, slice_node: ast.expr, node: ast.AST) -> PyType:
        """Parse generic type subscripts such as list[T], dict[K, V], Optional[T]."""
        if name == "Optional":
            return OptionalType(inner=self._parse_type(slice_node))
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
            return AttributeExpr(target=self._parse_expr(node.value), attribute=node.attr)

        if isinstance(node, ast.List):
            return ListLiteralExpr(elements=tuple(self._parse_expr(el) for el in node.elts))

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

    def _parse_compare(self, node: ast.Compare) -> ExprIR:
        """Parse comparison expressions including 'is None' and 'is not None'."""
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

    def _parse_call(self, node: ast.Call) -> CallExpr:
        """Parse function and Pydantic model constructor calls."""
        if isinstance(node.func, ast.Name):
            callee = node.func.id
            if callee in FORBIDDEN_DYNAMIC_CALLS:
                raise UnsupportedSyntaxError(
                    f"Dynamic builtin '{callee}()' is forbidden in PyCast.",
                    self._loc(node),
                )
        elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            callee = f"{node.func.value.id}.{node.func.attr}"
        else:
            raise UnsupportedSyntaxError("Unsupported call target.", self._loc(node))

        positional = tuple(self._parse_expr(arg) for arg in node.args)
        keywords: list[tuple[str, ExprIR]] = []
        for kw in node.keywords:
            if kw.arg is None:
                raise UnsupportedSyntaxError(
                    "Keyword unpacking (**kwargs) is not supported.",
                    self._loc(kw),
                )
            keywords.append((kw.arg, self._parse_expr(kw.value)))

        return CallExpr(
            callee=callee,
            positional_args=positional,
            keyword_args=tuple(keywords),
        )
