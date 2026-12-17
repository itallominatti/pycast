"""Semantic validator for PyCast ModuleIR before Rust code generation."""

import re

from pycast.domain.errors import SourceLocation, ValidationError
from pycast.domain.ir import FunctionIR, HttpMethod, ModelIR, ModuleIR, RouteIR
from pycast.domain.types import (
    DictType,
    ListType,
    ModelRefType,
    OptionalType,
    PrimitiveKind,
    PrimitiveType,
    PyType,
)

PATH_PARAM_PATTERN = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")

RUST_RESERVED_KEYWORDS = frozenset(
    {
        "as",
        "async",
        "await",
        "break",
        "const",
        "continue",
        "crate",
        "dyn",
        "else",
        "enum",
        "extern",
        "false",
        "fn",
        "for",
        "if",
        "impl",
        "in",
        "let",
        "loop",
        "match",
        "mod",
        "move",
        "mut",
        "pub",
        "ref",
        "return",
        "self",
        "Self",
        "static",
        "struct",
        "super",
        "trait",
        "true",
        "type",
        "unsafe",
        "use",
        "where",
        "while",
    }
)


class ModuleValidator:
    """Performs cross-entity semantic checks on a parsed ModuleIR."""

    def validate(self, module: ModuleIR) -> None:
        """Validate models, functions, routes, and type references."""
        model_names = self._validate_models(module.models)
        functions_by_name = self._validate_functions(module, model_names)
        self._validate_routes(module.routes, model_names, functions_by_name)

    def _validate_models(self, models: tuple[ModelIR, ...]) -> set[str]:
        """Ensure model names are unique, valid, and all field types resolve."""
        seen: set[str] = set()
        for model in models:
            if model.name in seen:
                raise ValidationError(f"Duplicate model '{model.name}'.", model.location)
            self._check_rust_identifier(model.name, model.location)
            seen.add(model.name)

        for model in models:
            seen_fields: set[str] = set()
            for field in model.fields:
                if field.name in seen_fields:
                    raise ValidationError(
                        f"Duplicate field '{field.name}' in model '{model.name}'.",
                        field.location,
                    )
                self._check_rust_identifier(field.name, field.location)
                seen_fields.add(field.name)
                self._validate_type_ref(field.py_type, seen, field.location)

        return seen

    def _validate_functions(
        self,
        module: ModuleIR,
        model_names: set[str],
    ) -> dict[str, FunctionIR]:
        """Validate standalone functions for naming and type references."""
        functions_by_name: dict[str, FunctionIR] = {}
        for func in module.functions:
            if func.name in functions_by_name:
                raise ValidationError(f"Duplicate function '{func.name}'.", func.location)
            self._check_rust_identifier(func.name, func.location)
            functions_by_name[func.name] = func
            for param in func.params:
                self._check_rust_identifier(param.name, param.location)
                self._validate_type_ref(param.py_type, model_names, param.location)
            self._validate_type_ref(func.return_type, model_names, func.location)
        return functions_by_name

    def _validate_routes(
        self,
        routes: tuple[RouteIR, ...],
        model_names: set[str],
        functions_by_name: dict[str, FunctionIR],
    ) -> None:
        """Validate FastAPI routes, path parameters, dependencies, and request body rules."""
        seen_handlers: set[str] = set()
        for route in routes:
            handler = route.handler
            if handler.name in seen_handlers:
                raise ValidationError(f"Duplicate route handler '{handler.name}'.", route.location)
            self._check_rust_identifier(handler.name, route.location)
            seen_handlers.add(handler.name)

            path_params = PATH_PARAM_PATTERN.findall(route.path)
            handler_params = {param.name: param for param in handler.params}

            for path_param in path_params:
                if path_param not in handler_params:
                    raise ValidationError(
                        f"Path parameter '{{{path_param}}}' in route '{route.path}' "
                        f"is missing from handler '{handler.name}'.",
                        route.location,
                    )
                param_type = handler_params[path_param].py_type
                if (
                    not isinstance(param_type, PrimitiveType)
                    or param_type.kind == PrimitiveKind.NONE
                ):
                    raise ValidationError(
                        f"Path parameter '{path_param}' in '{handler.name}' "
                        "must be a primitive type.",
                        handler_params[path_param].location,
                    )

            body_params = []
            for param in handler.params:
                self._check_rust_identifier(param.name, param.location)
                self._validate_type_ref(param.py_type, model_names, param.location)
                if param.depends_on is not None:
                    provider = functions_by_name.get(param.depends_on)
                    if provider is None:
                        raise ValidationError(
                            f"Dependency provider '{param.depends_on}' in route '{handler.name}' "
                            "is not a defined function.",
                            param.location,
                        )
                    if provider.return_type != param.py_type:
                        raise ValidationError(
                            f"Dependency '{param.name}' expects '{param.py_type.to_rust()}' "
                            f"but '{provider.name}' returns '{provider.return_type.to_rust()}'.",
                            param.location,
                        )
                    continue
                if isinstance(param.py_type, ModelRefType):
                    body_params.append(param)

            if len(body_params) > 1:
                raise ValidationError(
                    f"Route '{handler.name}' cannot declare multiple Pydantic body models.",
                    route.location,
                )

            if body_params and route.method in {HttpMethod.GET, HttpMethod.DELETE}:
                raise ValidationError(
                    f"HTTP {route.method.value.upper()} route '{handler.name}' "
                    "cannot accept a JSON body model.",
                    route.location,
                )

            self._validate_type_ref(handler.return_type, model_names, route.location)

    def _validate_type_ref(
        self,
        py_type: PyType,
        model_names: set[str],
        location: SourceLocation | None,
    ) -> None:
        """Recursively verify that all ModelRefType targets exist."""
        if isinstance(py_type, ModelRefType):
            if py_type.name not in model_names:
                raise ValidationError(
                    f"Unknown type '{py_type.name}'. "
                    "All custom types must be defined as Pydantic BaseModel classes.",
                    location,
                )
            return
        if isinstance(py_type, OptionalType):
            self._validate_type_ref(py_type.inner, model_names, location)
            return
        if isinstance(py_type, ListType):
            self._validate_type_ref(py_type.element, model_names, location)
            return
        if isinstance(py_type, DictType):
            self._validate_type_ref(py_type.key, model_names, location)
            self._validate_type_ref(py_type.value, model_names, location)

    def _check_rust_identifier(self, name: str, location: SourceLocation | None) -> None:
        """Reject identifiers that collide with Rust reserved keywords."""
        if name in RUST_RESERVED_KEYWORDS:
            raise ValidationError(
                f"Identifier '{name}' is a reserved Rust keyword. Please rename it.",
                location,
            )
