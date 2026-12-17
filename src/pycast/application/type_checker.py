"""Expression-level static type checker for PyCast ModuleIR."""

from pycast.domain.errors import SourceLocation, TypeCheckError
from pycast.domain.ir import (
    AssignStmt,
    AttributeExpr,
    AugAssignStmt,
    BinaryExpr,
    CallExpr,
    DjangoQuerySetExpr,
    ExprIR,
    ExprStmt,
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
    ReturnStmt,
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
    SharedStateType,
    UnionType,
)

NUMERIC_KINDS = frozenset({PrimitiveKind.INT, PrimitiveKind.FLOAT, PrimitiveKind.DECIMAL})


class ExpressionTypeChecker:
    """Validates static type compatibility of expressions before Rust compilation."""

    def check(self, module: ModuleIR) -> None:
        """Type-check all standalone functions and route handlers in a module."""
        models = {model.name: model for model in module.models}
        enums = {enum.name for enum in module.enums}
        functions = {func.name: func for func in module.functions}

        for func in module.functions:
            self._check_function(func, models, enums, functions)

        for route in module.routes:
            self._check_function(route.handler, models, enums, functions)

    def _check_function(
        self,
        func: FunctionIR,
        models: dict[str, ModelIR],
        enums: set[str],
        functions: dict[str, FunctionIR],
    ) -> None:
        """Type-check statements inside a function body."""
        scope: dict[str, PyType] = {param.name: param.py_type for param in func.params}
        self._check_block(func.body, scope, func.return_type, models, enums, functions)

    def _check_block(
        self,
        stmts: tuple[StatementIR, ...],
        scope: dict[str, PyType],
        expected_return: PyType,
        models: dict[str, ModelIR],
        enums: set[str],
        functions: dict[str, FunctionIR],
    ) -> None:
        """Type-check a block of statements with lexical scoping."""
        for stmt in stmts:
            if isinstance(stmt, VarDeclStmt):
                inferred = self._infer_expr(
                    stmt.value, scope, models, enums, functions, stmt.location
                )
                if inferred is not None and not self._is_assignable(stmt.py_type, inferred):
                    raise TypeCheckError(
                        f"Cannot assign '{inferred.to_rust()}' to variable '{stmt.name}' "
                        f"of type '{stmt.py_type.to_rust()}'.",
                        stmt.location,
                    )
                scope[stmt.name] = stmt.py_type
            elif isinstance(stmt, AssignStmt):
                target_type = scope.get(stmt.name)
                inferred = self._infer_expr(
                    stmt.value, scope, models, enums, functions, stmt.location
                )
                if (
                    target_type is not None
                    and inferred is not None
                    and not self._is_assignable(target_type, inferred)
                ):
                    raise TypeCheckError(
                        f"Cannot reassign '{inferred.to_rust()}' to '{stmt.name}' "
                        f"of type '{target_type.to_rust()}'.",
                        stmt.location,
                    )
            elif isinstance(stmt, AugAssignStmt):
                target_type = scope.get(stmt.name)
                inferred = self._infer_expr(
                    stmt.value, scope, models, enums, functions, stmt.location
                )
                if target_type is not None and inferred is not None:
                    self._check_binary_compat(
                        stmt.operator,
                        target_type,
                        inferred,
                        stmt.location,
                    )
            elif isinstance(stmt, ReturnStmt):
                if stmt.value is not None:
                    inferred = self._infer_expr(
                        stmt.value,
                        scope,
                        models,
                        enums,
                        functions,
                        stmt.location,
                    )
                    if inferred is not None and not self._is_assignable(expected_return, inferred):
                        raise TypeCheckError(
                            f"Return value of type '{inferred.to_rust()}' does not match "
                            f"declared return type '{expected_return.to_rust()}'.",
                            stmt.location,
                        )
            elif isinstance(stmt, IfStmt):
                self._infer_expr(stmt.condition, scope, models, enums, functions, None)
                self._check_block(
                    stmt.then_body, dict(scope), expected_return, models, enums, functions
                )
                self._check_block(
                    stmt.else_body, dict(scope), expected_return, models, enums, functions
                )
            elif isinstance(stmt, MatchStmt):
                self._infer_expr(stmt.subject, scope, models, enums, functions, None)
                for case in stmt.cases:
                    self._check_block(
                        case.body, dict(scope), expected_return, models, enums, functions
                    )
            elif isinstance(stmt, WhileStmt):
                self._infer_expr(stmt.condition, scope, models, enums, functions, None)
                self._check_block(stmt.body, dict(scope), expected_return, models, enums, functions)
            elif isinstance(stmt, ForRangeStmt):
                loop_scope = dict(scope)
                loop_scope[stmt.target] = PrimitiveType(PrimitiveKind.INT)
                self._check_block(stmt.body, loop_scope, expected_return, models, enums, functions)
            elif isinstance(stmt, ForIterStmt):
                iter_type = self._infer_expr(stmt.iterable, scope, models, enums, functions, None)
                loop_scope = dict(scope)
                if isinstance(iter_type, ListType):
                    loop_scope[stmt.target] = iter_type.element
                self._check_block(stmt.body, loop_scope, expected_return, models, enums, functions)
            elif isinstance(stmt, ExprStmt):
                self._infer_expr(stmt.expr, scope, models, enums, functions, None)

    def _infer_expr(
        self,
        expr: ExprIR,
        scope: dict[str, PyType],
        models: dict[str, ModelIR],
        enums: set[str],
        functions: dict[str, FunctionIR],
        location: SourceLocation | None,
    ) -> PyType | None:
        """Infer the static PyType of an expression and catch binary type mismatches."""
        if isinstance(expr, LiteralExpr):
            if expr.value is None:
                return PrimitiveType(PrimitiveKind.NONE)
            if isinstance(expr.value, bool):
                return PrimitiveType(PrimitiveKind.BOOL)
            if isinstance(expr.value, int):
                return PrimitiveType(PrimitiveKind.INT)
            if isinstance(expr.value, float):
                return PrimitiveType(PrimitiveKind.FLOAT)
            if isinstance(expr.value, str):
                return PrimitiveType(PrimitiveKind.STR)
            return None

        if isinstance(expr, VarExpr):
            return scope.get(expr.name)

        if isinstance(expr, FStringExpr):
            for arg in expr.args:
                self._infer_expr(arg, scope, models, enums, functions, location)
            return PrimitiveType(PrimitiveKind.STR)

        if isinstance(expr, UnaryExpr):
            inner = self._infer_expr(expr.operand, scope, models, enums, functions, location)
            if expr.operator == "!":
                return PrimitiveType(PrimitiveKind.BOOL)
            return inner

        if isinstance(expr, BinaryExpr):
            left = self._infer_expr(expr.left, scope, models, enums, functions, location)
            right = self._infer_expr(expr.right, scope, models, enums, functions, location)
            bool_ops = {
                "is_none",
                "is_some",
                "==",
                "!=",
                "<",
                "<=",
                ">",
                ">=",
                "&&",
                "||",
                "in",
                "not_in",
            }
            if expr.operator in bool_ops:
                return PrimitiveType(PrimitiveKind.BOOL)
            if left is not None and right is not None:
                return self._check_binary_compat(expr.operator, left, right, location)
            return left or right

        if isinstance(expr, AttributeExpr):
            if isinstance(expr.target, VarExpr) and expr.target.name in enums:
                return ModelRefType(name=expr.target.name)
            owner = self._infer_expr(expr.target, scope, models, enums, functions, location)
            if isinstance(owner, ModelRefType) and owner.name in models:
                for field in models[owner.name].fields:
                    if field.name == expr.attribute:
                        return field.py_type
            return None

        if isinstance(expr, IndexExpr):
            target = self._infer_expr(expr.target, scope, models, enums, functions, location)
            if isinstance(target, ListType):
                return target.element
            if isinstance(target, DictType):
                return target.value
            if isinstance(target, PrimitiveType) and target.kind == PrimitiveKind.STR:
                return PrimitiveType(PrimitiveKind.STR)
            return None

        if isinstance(expr, ListLiteralExpr):
            if not expr.elements:
                return None
            first = self._infer_expr(expr.elements[0], scope, models, enums, functions, location)
            return ListType(element=first) if first is not None else None

        if isinstance(expr, ListCompExpr):
            iter_type = self._infer_expr(expr.iterable, scope, models, enums, functions, location)
            comp_scope = dict(scope)
            if isinstance(iter_type, ListType):
                comp_scope[expr.target] = iter_type.element
            elt_type = self._infer_expr(
                expr.element, comp_scope, models, enums, functions, location
            )
            return ListType(element=elt_type) if elt_type is not None else None

        if isinstance(expr, DjangoQuerySetExpr):
            if expr.operation in {"count", "delete", "update", "aggregate"}:
                return PrimitiveType(PrimitiveKind.INT)
            if expr.operation == "exists":
                return PrimitiveType(PrimitiveKind.BOOL)
            if expr.operation == "first":
                return OptionalType(inner=ModelRefType(name=expr.model_name))
            if expr.operation in {"get", "create", "update_or_create"}:
                return ModelRefType(name=expr.model_name)
            return ListType(element=ModelRefType(name=expr.model_name))

        if isinstance(expr, CallExpr):
            if expr.callee == "Response" and expr.positional_args:
                return self._infer_expr(
                    expr.positional_args[0], scope, models, enums, functions, location
                )
            if expr.callee == "len":
                return PrimitiveType(PrimitiveKind.INT)
            if expr.callee in {"sum", "min", "max"} and expr.positional_args:
                arg_type = self._infer_expr(
                    expr.positional_args[0], scope, models, enums, functions, location
                )
                if isinstance(arg_type, ListType):
                    return arg_type.element
                return PrimitiveType(PrimitiveKind.INT)
            if expr.callee == "sorted" and expr.positional_args:
                return self._infer_expr(
                    expr.positional_args[0], scope, models, enums, functions, location
                )
            if expr.callee in {"httpx.get", "verify_jwt"}:
                return PrimitiveType(PrimitiveKind.STR)
            if expr.callee in models:
                return ModelRefType(name=expr.callee)
            if expr.callee in functions:
                return functions[expr.callee].return_type
            return None

        if isinstance(expr, MethodCallExpr):
            receiver = self._infer_expr(expr.receiver, scope, models, enums, functions, location)
            if isinstance(receiver, SharedStateType) and expr.method == "get":
                return receiver.inner
            if isinstance(receiver, PrimitiveType) and receiver.kind == PrimitiveKind.STR:
                if expr.method in {"upper", "lower", "strip", "replace"}:
                    return PrimitiveType(PrimitiveKind.STR)
                if expr.method in {"startswith", "endswith"}:
                    return PrimitiveType(PrimitiveKind.BOOL)
                if expr.method == "split":
                    return ListType(element=PrimitiveType(PrimitiveKind.STR))
            if isinstance(receiver, PrimitiveType) and receiver.kind == PrimitiveKind.DATABASE:
                if expr.method in {"execute", "fetch_scalar_int"}:
                    return PrimitiveType(PrimitiveKind.INT)
                if expr.method == "fetch_scalar_str":
                    return PrimitiveType(PrimitiveKind.STR)
                if (
                    expr.method == "fetch_one_as"
                    and expr.args
                    and isinstance(expr.args[0], VarExpr)
                ):
                    return ModelRefType(name=expr.args[0].name)
                if (
                    expr.method == "fetch_all_as"
                    and expr.args
                    and isinstance(expr.args[0], VarExpr)
                ):
                    return ListType(element=ModelRefType(name=expr.args[0].name))
            return None

        return None

    @staticmethod
    def _check_binary_compat(
        operator: str,
        left: PyType,
        right: PyType,
        location: SourceLocation | None,
    ) -> PyType:
        """Reject incompatible operand types in binary arithmetic expressions."""
        if (
            isinstance(left, PrimitiveType)
            and isinstance(right, PrimitiveType)
            and left.kind == PrimitiveKind.STR
            and right.kind == PrimitiveKind.STR
            and operator == "+"
        ):
            return left

        if (
            isinstance(left, PrimitiveType)
            and isinstance(right, PrimitiveType)
            and left.kind in NUMERIC_KINDS
            and right.kind in NUMERIC_KINDS
        ):
            if PrimitiveKind.FLOAT in {left.kind, right.kind}:
                return PrimitiveType(PrimitiveKind.FLOAT)
            return left

        raise TypeCheckError(
            f"Incompatible operand types for '{operator}': "
            f"'{left.to_rust()}' and '{right.to_rust()}'.",
            location,
        )

    @staticmethod
    def _is_assignable(target: PyType, source: PyType) -> bool:
        """Return True if a value of type source can be assigned to target."""
        if target == source:
            return True
        if isinstance(target, UnionType):
            return any(
                ExpressionTypeChecker._is_assignable(variant, source)
                for variant in target.variants
            )
        if isinstance(target, OptionalType):
            if isinstance(source, PrimitiveType) and source.kind == PrimitiveKind.NONE:
                return True
            return ExpressionTypeChecker._is_assignable(target.inner, source)
        return (
            isinstance(target, PrimitiveType)
            and target.kind == PrimitiveKind.FLOAT
            and isinstance(source, PrimitiveType)
            and source.kind == PrimitiveKind.INT
        )
