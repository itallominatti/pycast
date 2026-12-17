"""Intermediate Representation (IR) models for PyCast."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from pycast.domain.errors import SourceLocation
from pycast.domain.types import PyType


class HttpMethod(Enum):
    """Supported HTTP methods for FastAPI routes."""

    GET = "get"
    POST = "post"
    PUT = "put"
    PATCH = "patch"
    DELETE = "delete"


@dataclass(frozen=True)
class ExprIR:
    """Base expression node in the IR."""


@dataclass(frozen=True)
class LiteralExpr(ExprIR):
    """Scalar literal expression."""

    value: int | float | str | bool | None


@dataclass(frozen=True)
class VarExpr(ExprIR):
    """Variable reference expression."""

    name: str


@dataclass(frozen=True)
class BinaryExpr(ExprIR):
    """Binary arithmetic, logical, membership, or comparison expression."""

    left: ExprIR
    operator: str
    right: ExprIR


@dataclass(frozen=True)
class UnaryExpr(ExprIR):
    """Unary expression such as negation or logical not."""

    operator: str
    operand: ExprIR


@dataclass(frozen=True)
class AttributeExpr(ExprIR):
    """Attribute access expression such as obj.field."""

    target: ExprIR
    attribute: str


@dataclass(frozen=True)
class IndexExpr(ExprIR):
    """Indexing expression such as items[0] or mapping[key]."""

    target: ExprIR
    index: ExprIR


@dataclass(frozen=True)
class SliceExpr(ExprIR):
    """Slice expression such as items[start:stop]."""

    target: ExprIR
    start: ExprIR | None
    stop: ExprIR | None


@dataclass(frozen=True)
class ListLiteralExpr(ExprIR):
    """List literal expression."""

    elements: tuple[ExprIR, ...]


@dataclass(frozen=True)
class DictLiteralExpr(ExprIR):
    """Typed dictionary literal expression."""

    entries: tuple[tuple[ExprIR, ExprIR], ...]


@dataclass(frozen=True)
class ListCompExpr(ExprIR):
    """List comprehension expression [elt for target in iter if cond]."""

    element: ExprIR
    target: str
    iterable: ExprIR
    condition: ExprIR | None = None


@dataclass(frozen=True)
class DictCompExpr(ExprIR):
    """Dictionary comprehension expression {k: v for target in iter if cond}."""

    key: ExprIR
    value: ExprIR
    target: str
    iterable: ExprIR
    condition: ExprIR | None = None


@dataclass(frozen=True)
class SetCompExpr(ExprIR):
    """Set comprehension expression {elt for target in iter if cond}."""

    element: ExprIR
    target: str
    iterable: ExprIR
    condition: ExprIR | None = None


@dataclass(frozen=True)
class GeneratorExpr(ExprIR):
    """Generator expression (elt for target in iter if cond)."""

    element: ExprIR
    target: str
    iterable: ExprIR
    condition: ExprIR | None = None


@dataclass(frozen=True)
class LambdaExpr(ExprIR):
    """Anonymous lambda expression compiled to a Rust closure."""

    params: tuple[str, ...]
    body: ExprIR


@dataclass(frozen=True)
class FStringExpr(ExprIR):
    """Formatted string literal decomposed into format template and args."""

    template: str
    args: tuple[ExprIR, ...]


@dataclass(frozen=True)
class MethodCallExpr(ExprIR):
    """Method invocation on a receiver expression such as name.upper()."""

    receiver: ExprIR
    method: str
    args: tuple[ExprIR, ...] = ()


@dataclass(frozen=True)
class OrmFilterExpr:
    """Composable Django ORM filter predicate supporting Q(), &, |, ~, and lookups."""

    kind: str
    field: str = ""
    lookup: str = "exact"
    value: ExprIR | None = None
    children: tuple[OrmFilterExpr, ...] = ()


@dataclass(frozen=True)
class OrmColumnRefExpr(ExprIR):
    """Django F('col') or OuterRef('col') SQL column reference."""

    column: str
    is_outer_ref: bool = False


@dataclass(frozen=True)
class OrmSubqueryExpr(ExprIR):
    """Django Subquery(queryset) expression compiled to a correlated SQL subquery."""

    queryset: DjangoQuerySetExpr


@dataclass(frozen=True)
class OrmAnnotationIR:
    """Django annotate(alias=Count/Sum/Avg/Min/Max('field')) clause."""

    alias: str
    func: str
    field: str


@dataclass(frozen=True)
class DjangoQuerySetExpr(ExprIR):
    """Django ORM QuerySet supporting filter, exclude, Q, F, annotate, Subquery, CRUD, tx."""

    model_name: str
    operation: str
    filters: tuple[tuple[str, ExprIR], ...] = ()
    excludes: tuple[tuple[str, ExprIR], ...] = ()
    q_filters: tuple[OrmFilterExpr, ...] = ()
    annotations: tuple[OrmAnnotationIR, ...] = ()
    selected_fields: tuple[str, ...] = ()
    update_fields: tuple[tuple[str, ExprIR], ...] = ()
    order_by: tuple[str, ...] = ()
    related: tuple[str, ...] = ()
    distinct: bool = False
    select_for_update: bool = False


@dataclass(frozen=True)
class CallExpr(ExprIR):
    """Function or model constructor call expression."""

    callee: str
    positional_args: tuple[ExprIR, ...] = ()
    keyword_args: tuple[tuple[str, ExprIR], ...] = ()


@dataclass(frozen=True)
class StatementIR:
    """Base statement node in the IR."""


@dataclass(frozen=True)
class VarDeclStmt(StatementIR):
    """Typed local variable declaration."""

    name: str
    py_type: PyType
    value: ExprIR
    mutable: bool = True
    location: SourceLocation | None = None


@dataclass(frozen=True)
class AssignStmt(StatementIR):
    """Reassignment to an existing variable."""

    name: str
    value: ExprIR
    location: SourceLocation | None = None


@dataclass(frozen=True)
class AugAssignStmt(StatementIR):
    """Augmented assignment such as x += 1."""

    name: str
    operator: str
    value: ExprIR
    location: SourceLocation | None = None


@dataclass(frozen=True)
class ReturnStmt(StatementIR):
    """Return statement inside a function or route handler."""

    value: ExprIR | None
    location: SourceLocation | None = None


@dataclass(frozen=True)
class RaiseHttpExceptionStmt(StatementIR):
    """FastAPI HTTPException raise translated to Rust AppError."""

    status_code: int
    detail: ExprIR
    location: SourceLocation | None = None


@dataclass(frozen=True)
class IfStmt(StatementIR):
    """Conditional branch statement."""

    condition: ExprIR
    then_body: tuple[StatementIR, ...]
    else_body: tuple[StatementIR, ...] = ()


@dataclass(frozen=True)
class MatchCaseIR:
    """Single branch inside a Python match/case statement."""

    pattern: ExprIR | None
    body: tuple[StatementIR, ...]


@dataclass(frozen=True)
class MatchStmt(StatementIR):
    """Pattern matching statement translated to Rust match."""

    subject: ExprIR
    cases: tuple[MatchCaseIR, ...]


@dataclass(frozen=True)
class WhileStmt(StatementIR):
    """While loop statement."""

    condition: ExprIR
    body: tuple[StatementIR, ...]


@dataclass(frozen=True)
class ForRangeStmt(StatementIR):
    """For loop over range(start, stop)."""

    target: str
    start: ExprIR
    stop: ExprIR
    body: tuple[StatementIR, ...]


@dataclass(frozen=True)
class ForIterStmt(StatementIR):
    """For loop iterating over a collection expression."""

    target: str
    iterable: ExprIR
    body: tuple[StatementIR, ...]


@dataclass(frozen=True)
class TryExceptStmt(StatementIR):
    """Try/except statement compiled to an inline Result block with optional typed capture."""

    try_body: tuple[StatementIR, ...]
    except_body: tuple[StatementIR, ...]
    exception_type: str | None = None
    exception_var: str | None = None


@dataclass(frozen=True)
class WithStmt(StatementIR):
    """Context manager statement (with transaction.atomic() or RAII scoped guard)."""

    context_expr: ExprIR
    body: tuple[StatementIR, ...]
    target_var: str | None = None
    is_atomic_tx: bool = False


@dataclass(frozen=True)
class ExprStmt(StatementIR):
    """Standalone expression statement."""

    expr: ExprIR


@dataclass(frozen=True)
class FieldConstraints:
    """Pydantic Field validation constraints compiled to Rust checks."""

    gt: int | float | None = None
    ge: int | float | None = None
    lt: int | float | None = None
    le: int | float | None = None
    min_length: int | None = None
    max_length: int | None = None
    pattern: str | None = None

    def has_any(self) -> bool:
        """Return True if at least one constraint is configured."""
        return any(
            value is not None
            for value in (
                self.gt,
                self.ge,
                self.lt,
                self.le,
                self.min_length,
                self.max_length,
                self.pattern,
            )
        )


@dataclass(frozen=True)
class FieldIR:
    """Single typed field inside a Pydantic BaseModel."""

    name: str
    py_type: PyType
    default: ExprIR | None = None
    constraints: FieldConstraints = field(default_factory=FieldConstraints)
    location: SourceLocation | None = None


@dataclass(frozen=True)
class FieldValidatorIR:
    """Pydantic @field_validator method compiled into Rust validate()."""

    field_name: str
    func: FunctionIR


@dataclass(frozen=True)
class SerializerMethodIR:
    """DRF SerializerMethodField backed by a get_<field>(self) method."""

    field_name: str
    func: FunctionIR


@dataclass(frozen=True)
class ModelIR:
    """Pydantic BaseModel, BaseSettings, DRF Serializer, Django Model, or @dataclass."""

    name: str
    fields: tuple[FieldIR, ...]
    validators: tuple[FieldValidatorIR, ...] = ()
    computed_methods: tuple[SerializerMethodIR, ...] = ()
    methods: tuple[FunctionIR, ...] = ()
    is_settings: bool = False
    is_dataclass: bool = False
    db_table: str | None = None
    base_models: tuple[str, ...] = ()
    source_module: str | None = None
    location: SourceLocation | None = None


@dataclass(frozen=True)
class EnumVariantIR:
    """Single variant inside a Python Enum class."""

    name: str
    value: str | int


@dataclass(frozen=True)
class EnumIR:
    """Python Enum class mapped to a Rust serde enum."""

    name: str
    variants: tuple[EnumVariantIR, ...]
    source_module: str | None = None
    location: SourceLocation | None = None


@dataclass(frozen=True)
class ParamIR:
    """Typed parameter of a function or FastAPI route handler."""

    name: str
    py_type: PyType
    default: ExprIR | None = None
    depends_on: str | None = None
    header_alias: str | None = None
    is_header: bool = False
    cookie_alias: str | None = None
    is_cookie: bool = False
    location: SourceLocation | None = None


@dataclass(frozen=True)
class TraitIR:
    """Python ABC or Protocol interface compiled to a Rust pub trait."""

    name: str
    methods: tuple[FunctionIR, ...]
    location: SourceLocation | None = None


@dataclass(frozen=True)
class FunctionIR:
    """Standalone typed Python function or class method."""

    name: str
    params: tuple[ParamIR, ...]
    return_type: PyType
    body: tuple[StatementIR, ...]
    is_async: bool = False
    decorator_kind: str = "function"
    source_module: str | None = None
    location: SourceLocation | None = None


@dataclass(frozen=True)
class RouteIR:
    """FastAPI or DRF route definition mapped to an Axum handler."""

    method: HttpMethod
    path: str
    handler: FunctionIR
    status_code: int = 200
    router_var: str | None = None
    requires_auth: bool = False
    custom_permissions: tuple[str, ...] = ()
    page_size: int | None = None
    throttle_rpm: int | None = None
    uses_request_user: bool = False
    uses_request_query_params: bool = False
    uses_request_meta: bool = False
    location: SourceLocation | None = None


@dataclass(frozen=True)
class RouterIncludeIR:
    """app.include_router(router, prefix=...) registration."""

    router_var: str
    prefix: str = ""
    location: SourceLocation | None = None


@dataclass(frozen=True)
class CorsConfig:
    """FastAPI CORSMiddleware configuration mapped to tower-http CorsLayer."""

    allow_origins: tuple[str, ...] = ("*",)
    allow_methods: tuple[str, ...] = ("*",)
    allow_headers: tuple[str, ...] = ("*",)


@dataclass(frozen=True)
class SubModuleIR:
    """Local Python module emitted as a dedicated Rust submodule file."""

    name: str
    models: tuple[ModelIR, ...] = ()
    enums: tuple[EnumIR, ...] = ()
    functions: tuple[FunctionIR, ...] = ()
    routes: tuple[RouteIR, ...] = ()
    router_prefixes: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class PermissionIR:
    """Custom DRF BasePermission subclass compiled to a Rust guard function."""

    name: str
    func: FunctionIR


@dataclass(frozen=True)
class ModuleIR:
    """Top-level compiled Python module IR."""

    name: str
    app_var: str | None
    models: tuple[ModelIR, ...]
    functions: tuple[FunctionIR, ...]
    routes: tuple[RouteIR, ...]
    enums: tuple[EnumIR, ...] = ()
    traits: tuple[TraitIR, ...] = ()
    permissions: tuple[PermissionIR, ...] = ()
    submodules: tuple[SubModuleIR, ...] = ()
    local_imports: tuple[str, ...] = ()
    imported_modules: tuple[str, ...] = ()
    router_prefixes: tuple[tuple[str, str], ...] = ()
    router_includes: tuple[RouterIncludeIR, ...] = ()
    cors: CorsConfig | None = None
    uses_httpx: bool = False
    uses_database: bool = False
    uses_shared_state: bool = False
    uses_jwt: bool = False
    uses_multipart: bool = False
    uses_throttle: bool = False
    uses_chrono: bool = False
