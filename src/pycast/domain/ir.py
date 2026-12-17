"""Intermediate Representation (IR) models for PyCast."""

from dataclasses import dataclass, field
from enum import Enum

from pycast.domain.errors import SourceLocation
from pycast.domain.types import PyType


class HttpMethod(Enum):
    """Supported HTTP methods for FastAPI routes."""

    GET = "get"
    POST = "post"
    PUT = "put"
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
    """Binary arithmetic or comparison expression."""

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
class ListLiteralExpr(ExprIR):
    """List literal expression."""

    elements: tuple[ExprIR, ...]


@dataclass(frozen=True)
class FStringExpr(ExprIR):
    """Formatted string literal decomposed into format template and args."""

    template: str
    args: tuple[ExprIR, ...]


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


@dataclass(frozen=True)
class AssignStmt(StatementIR):
    """Reassignment to an existing variable."""

    name: str
    value: ExprIR


@dataclass(frozen=True)
class AugAssignStmt(StatementIR):
    """Augmented assignment such as x += 1."""

    name: str
    operator: str
    value: ExprIR


@dataclass(frozen=True)
class ReturnStmt(StatementIR):
    """Return statement inside a function or route handler."""

    value: ExprIR | None


@dataclass(frozen=True)
class RaiseHttpExceptionStmt(StatementIR):
    """FastAPI HTTPException raise translated to Rust AppError."""

    status_code: int
    detail: ExprIR


@dataclass(frozen=True)
class IfStmt(StatementIR):
    """Conditional branch statement."""

    condition: ExprIR
    then_body: tuple[StatementIR, ...]
    else_body: tuple[StatementIR, ...] = ()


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
class ModelIR:
    """Pydantic BaseModel or BaseSettings definition mapped to a Rust struct."""

    name: str
    fields: tuple[FieldIR, ...]
    is_settings: bool = False
    location: SourceLocation | None = None


@dataclass(frozen=True)
class ParamIR:
    """Typed parameter of a function or FastAPI route handler."""

    name: str
    py_type: PyType
    default: ExprIR | None = None
    depends_on: str | None = None
    location: SourceLocation | None = None


@dataclass(frozen=True)
class FunctionIR:
    """Standalone typed Python function."""

    name: str
    params: tuple[ParamIR, ...]
    return_type: PyType
    body: tuple[StatementIR, ...]
    is_async: bool = False
    location: SourceLocation | None = None


@dataclass(frozen=True)
class RouteIR:
    """FastAPI route definition mapped to an Axum handler."""

    method: HttpMethod
    path: str
    handler: FunctionIR
    status_code: int = 200
    location: SourceLocation | None = None


@dataclass(frozen=True)
class CorsConfig:
    """FastAPI CORSMiddleware configuration mapped to tower-http CorsLayer."""

    allow_origins: tuple[str, ...] = ("*",)
    allow_methods: tuple[str, ...] = ("*",)
    allow_headers: tuple[str, ...] = ("*",)


@dataclass(frozen=True)
class ModuleIR:
    """Top-level compiled Python module IR."""

    name: str
    app_var: str | None
    models: tuple[ModelIR, ...]
    functions: tuple[FunctionIR, ...]
    routes: tuple[RouteIR, ...]
    local_imports: tuple[str, ...] = ()
    cors: CorsConfig | None = None
