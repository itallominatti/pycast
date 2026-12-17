"""Semantic validator for PyCast ModuleIR before type-checking and Rust code generation."""

import re

from pycast.domain.errors import SourceLocation, ValidationError
from pycast.domain.ir import EnumIR, FunctionIR, HttpMethod, ModelIR, ModuleIR, RouteIR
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
        """Validate enums, traits, models, inheritance, functions, dependencies, and routes."""
        enum_names = self._validate_enums(module.enums)
        trait_names = {trait.name for trait in module.traits}
        model_names = self._validate_models(module.models, enum_names, trait_names)
        known_types = model_names | enum_names | trait_names
        functions_by_name = self._validate_functions(module, known_types)
        self._validate_dependency_graph(functions_by_name)
        self._validate_routes(module.routes, model_names, known_types, functions_by_name)

    def _validate_enums(self, enums: tuple[EnumIR, ...]) -> set[str]:
        """Ensure enum names and variants are unique and valid Rust identifiers."""
        seen: set[str] = set()
        for enum in enums:
            if enum.name in seen:
                raise ValidationError(f"Duplicate enum '{enum.name}'.", enum.location)
            self._check_rust_identifier(enum.name, enum.location)
            seen.add(enum.name)
            seen_variants: set[str] = set()
            for variant in enum.variants:
                if variant.name in seen_variants:
                    raise ValidationError(
                        f"Duplicate variant '{variant.name}' in enum '{enum.name}'.",
                        enum.location,
                    )
                self._check_rust_identifier(variant.name, enum.location)
                seen_variants.add(variant.name)
        return seen

    def _validate_models(
        self,
        models: tuple[ModelIR, ...],
        enum_names: set[str],
        trait_names: set[str] | None = None,
    ) -> set[str]:
        """Ensure model names, base classes, and all field types resolve."""
        traits = trait_names or set()
        seen: set[str] = set()
        models_by_name: dict[str, ModelIR] = {}
        for model in models:
            if model.name in seen or model.name in enum_names:
                raise ValidationError(f"Duplicate model '{model.name}'.", model.location)
            self._check_rust_identifier(model.name, model.location)
            seen.add(model.name)
            models_by_name[model.name] = model

        known_types = seen | enum_names | traits
        for model in models:
            for base in model.base_models:
                if base not in models_by_name and base not in traits:
                    raise ValidationError(
                        f"Model '{model.name}' inherits from unknown base model '{base}'.",
                        model.location,
                    )
            self._detect_inheritance_cycle(model.name, models_by_name, set(), model.location)
            seen_fields: set[str] = set()
            for field in model.fields:
                if field.name in seen_fields:
                    raise ValidationError(
                        f"Duplicate field '{field.name}' in model '{model.name}'.",
                        field.location,
                    )
                self._check_rust_identifier(field.name, field.location)
                seen_fields.add(field.name)
                self._validate_type_ref(field.py_type, known_types, field.location)

        return seen

    def _detect_inheritance_cycle(
        self,
        name: str,
        models_by_name: dict[str, ModelIR],
        visiting: set[str],
        location: SourceLocation | None,
    ) -> None:
        """Detect cyclic inheritance among Pydantic models."""
        if name in visiting:
            raise ValidationError(f"Cyclic model inheritance detected at '{name}'.", location)
        visiting.add(name)
        for base in models_by_name[name].base_models:
            if base in models_by_name:
                self._detect_inheritance_cycle(base, models_by_name, visiting, location)
        visiting.remove(name)

    def _validate_functions(
        self,
        module: ModuleIR,
        known_types: set[str],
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
                self._validate_type_ref(param.py_type, known_types, param.location)
            self._validate_type_ref(func.return_type, known_types, func.location)
        return functions_by_name

    def _validate_dependency_graph(self, functions_by_name: dict[str, FunctionIR]) -> None:
        """Validate chained Depends(...) across provider functions and detect cycles."""
        for func in functions_by_name.values():
            for param in func.params:
                if param.depends_on is not None:
                    provider = functions_by_name.get(param.depends_on)
                    if provider is None:
                        raise ValidationError(
                            f"Dependency provider '{param.depends_on}' in '{func.name}' "
                            "is not a defined function.",
                            param.location,
                        )
                    if provider.return_type != param.py_type:
                        raise ValidationError(
                            f"Dependency '{param.name}' expects '{param.py_type.to_rust()}' "
                            f"but '{provider.name}' returns '{provider.return_type.to_rust()}'.",
                            param.location,
                        )
            self._detect_depends_cycle(func.name, functions_by_name, set(), func.location)

    def _detect_depends_cycle(
        self,
        func_name: str,
        functions_by_name: dict[str, FunctionIR],
        visiting: set[str],
        location: SourceLocation | None,
    ) -> None:
        """Detect cyclic Depends(...) chains."""
        if func_name in visiting:
            raise ValidationError(f"Cyclic Depends() chain detected at '{func_name}'.", location)
        visiting.add(func_name)
        for param in functions_by_name[func_name].params:
            if param.depends_on is not None:
                self._detect_depends_cycle(param.depends_on, functions_by_name, visiting, location)
        visiting.remove(func_name)

    def _validate_routes(
        self,
        routes: tuple[RouteIR, ...],
        model_names: set[str],
        known_types: set[str],
        functions_by_name: dict[str, FunctionIR],
    ) -> None:
        """Validate FastAPI routes, path parameters, dependencies, headers, and body rules."""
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
                self._validate_type_ref(param.py_type, known_types, param.location)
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
                if param.is_header or param.is_cookie:
                    continue
                if isinstance(param.py_type, SharedStateType):
                    continue
                if isinstance(param.py_type, PrimitiveType) and param.py_type.kind in {
                    PrimitiveKind.DATABASE,
                    PrimitiveKind.BACKGROUND_TASKS,
                    PrimitiveKind.UPLOAD_FILE,
                }:
                    continue
                if isinstance(param.py_type, ModelRefType) and param.py_type.name in model_names:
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

            self._validate_type_ref(handler.return_type, known_types, route.location)

    def _validate_type_ref(
        self,
        py_type: PyType,
        known_types: set[str],
        location: SourceLocation | None,
    ) -> None:
        """Recursively verify that all ModelRefType targets exist."""
        if isinstance(py_type, ModelRefType):
            if py_type.name not in known_types:
                raise ValidationError(
                    f"Unknown type '{py_type.name}'. "
                    "All custom types must be defined as Pydantic BaseModel or Enum classes.",
                    location,
                )
            return
        if isinstance(py_type, (OptionalType, SharedStateType)):
            self._validate_type_ref(py_type.inner, known_types, location)
            return
        if isinstance(py_type, ListType):
            self._validate_type_ref(py_type.element, known_types, location)
            return
        if isinstance(py_type, DictType):
            self._validate_type_ref(py_type.key, known_types, location)
            self._validate_type_ref(py_type.value, known_types, location)
            return
        if isinstance(py_type, UnionType):
            for variant in py_type.variants:
                self._validate_type_ref(variant, known_types, location)

    def _check_rust_identifier(self, name: str, location: SourceLocation | None) -> None:
        """Reject identifiers that collide with Rust reserved keywords."""
        if name in RUST_RESERVED_KEYWORDS:
            raise ValidationError(
                f"Identifier '{name}' is a reserved Rust keyword. Please rename it.",
                location,
            )
