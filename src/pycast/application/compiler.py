"""Application service orchestrating PyCast check, type-check, and Rust build pipelines."""

from dataclasses import dataclass, replace
from pathlib import Path

from pycast.application.parser import StrictPythonParser
from pycast.application.type_checker import ExpressionTypeChecker
from pycast.application.validator import ModuleValidator
from pycast.domain.ir import (
    EnumIR,
    FieldIR,
    FunctionIR,
    ModelIR,
    ModuleIR,
    PermissionIR,
    RouteIR,
    SubModuleIR,
    TraitIR,
)
from pycast.infrastructure.project_emitter import RustProjectEmitter
from pycast.infrastructure.rust_codegen import RustCodeGenerator
from pycast.plugins.registry import PluginRegistry


@dataclass(frozen=True)
class BuildResult:
    """Outcome of compiling a Python source file to a Rust project."""

    module: ModuleIR
    written_files: tuple[Path, ...]
    main_rs: str
    submodule_files: dict[str, str]


def _join_route_paths(*parts: str) -> str:
    """Combine APIRouter prefixes and route paths into a normalized URI path."""
    cleaned = [part.strip("/") for part in parts if part and part.strip("/")]
    return "/" + "/".join(cleaned) if cleaned else "/"


class PyCastCompiler:
    """High-level compiler facade coordinating parsing, validation, type checking, and emission."""

    def __init__(self, plugins: PluginRegistry | None = None) -> None:
        """Initialize validator, expression type checker, plugins, and emitter collaborators."""
        self._plugins = plugins or PluginRegistry.with_builtins()
        self._validator = ModuleValidator()
        self._type_checker = ExpressionTypeChecker()
        self._emitter = RustProjectEmitter()

    def check_source(
        self,
        source: str,
        file_path: str = "<memory>",
        module_name: str = "app",
        infer_types: bool = False,
    ) -> ModuleIR:
        """Parse, validate, flatten inheritance, and type-check Python source text."""
        parser = StrictPythonParser(
            file_path=file_path,
            plugins=self._plugins,
            infer_types=infer_types,
        )
        module = parser.parse(source, module_name=module_name)
        return self._finalize_module(module)

    def check_file(self, source_path: Path, infer_types: bool = False) -> ModuleIR:
        """Read, parse (including local module imports and APIRouters), and type-check a project."""
        resolved = source_path.resolve()
        base_dir = resolved.parent
        visited: set[Path] = set()
        merged = self._load_module_graph(resolved, base_dir, visited, infer_types=infer_types)
        return self._finalize_module(merged)

    def _finalize_module(self, module: ModuleIR) -> ModuleIR:
        """Run semantic validation, flatten BaseModel inheritance, and check expressions."""
        self._validator.validate(module)
        flattened = self._flatten_model_inheritance(module)
        self._type_checker.check(flattened)
        return flattened

    def _load_module_graph(
        self,
        entry_path: Path,
        base_dir: Path,
        visited: set[Path],
        infer_types: bool = False,
    ) -> ModuleIR:
        """Recursively parse entry module and its local Python dependencies."""
        visited.add(entry_path)
        source = entry_path.read_text(encoding="utf-8")
        parser = StrictPythonParser(
            file_path=str(entry_path),
            base_dir=base_dir,
            plugins=self._plugins,
            infer_types=infer_types,
        )
        entry_module = parser.parse(source, module_name=entry_path.stem)

        submodules: list[SubModuleIR] = []
        collected_models: list[ModelIR] = []
        collected_enums: list[EnumIR] = []
        collected_traits: list[TraitIR] = []
        collected_permissions: list[PermissionIR] = []
        collected_functions: list[FunctionIR] = []
        collected_routes: list[RouteIR] = []
        imported_modules: set[str] = set(entry_module.imported_modules)
        router_prefixes: dict[str, str] = dict(entry_module.router_prefixes)
        uses_httpx = entry_module.uses_httpx
        uses_database = entry_module.uses_database
        uses_shared_state = entry_module.uses_shared_state
        uses_jwt = entry_module.uses_jwt
        uses_multipart = entry_module.uses_multipart
        uses_throttle = entry_module.uses_throttle
        uses_chrono = entry_module.uses_chrono

        for dotted_name in entry_module.local_imports:
            dep_path = (base_dir.joinpath(*dotted_name.split("."))).with_suffix(".py").resolve()
            if dep_path in visited:
                continue
            dep_module = self._load_module_graph(
                dep_path, base_dir, visited, infer_types=infer_types
            )
            mod_name = dotted_name.replace(".", "_")

            own_models = tuple(
                replace(m, source_module=mod_name)
                for m in dep_module.models
                if m.source_module is None
            )
            own_enums = tuple(
                replace(e, source_module=mod_name)
                for e in dep_module.enums
                if e.source_module is None
            )
            own_funcs = tuple(
                replace(f, source_module=mod_name)
                for f in dep_module.functions
                if f.source_module is None
            )

            submodules.extend(dep_module.submodules)
            submodules.append(
                SubModuleIR(
                    name=mod_name,
                    models=own_models,
                    enums=own_enums,
                    functions=own_funcs,
                    routes=dep_module.routes,
                    router_prefixes=dep_module.router_prefixes,
                )
            )

            collected_models.extend(m for m in dep_module.models if m.source_module is not None)
            collected_models.extend(own_models)
            collected_enums.extend(e for e in dep_module.enums if e.source_module is not None)
            collected_enums.extend(own_enums)
            collected_traits.extend(dep_module.traits)
            collected_permissions.extend(dep_module.permissions)
            collected_functions.extend(
                f for f in dep_module.functions if f.source_module is not None
            )
            collected_functions.extend(own_funcs)
            collected_routes.extend(dep_module.routes)
            imported_modules.update(dep_module.imported_modules)
            router_prefixes.update(dict(dep_module.router_prefixes))
            uses_httpx = uses_httpx or dep_module.uses_httpx
            uses_database = uses_database or dep_module.uses_database
            uses_shared_state = uses_shared_state or dep_module.uses_shared_state
            uses_jwt = uses_jwt or dep_module.uses_jwt
            uses_multipart = uses_multipart or dep_module.uses_multipart
            uses_throttle = uses_throttle or dep_module.uses_throttle
            uses_chrono = uses_chrono or dep_module.uses_chrono

        collected_models.extend(entry_module.models)
        collected_enums.extend(entry_module.enums)
        collected_traits.extend(entry_module.traits)
        collected_permissions.extend(entry_module.permissions)
        collected_functions.extend(entry_module.functions)
        collected_routes.extend(entry_module.routes)

        include_prefixes = {inc.router_var: inc.prefix for inc in entry_module.router_includes}
        own_router_prefixes = dict(entry_module.router_prefixes)
        resolved_routes: list[RouteIR] = []
        for route in collected_routes:
            if route.router_var is not None:
                router_prefix = own_router_prefixes.get(route.router_var, "")
                include_prefix = include_prefixes.get(route.router_var, "")
                if router_prefix or include_prefix:
                    full_path = _join_route_paths(include_prefix, router_prefix, route.path)
                    next_var = None if route.router_var in include_prefixes else route.router_var
                    resolved_routes.append(replace(route, path=full_path, router_var=next_var))
                else:
                    resolved_routes.append(route)
            else:
                resolved_routes.append(route)

        return ModuleIR(
            name=entry_module.name,
            app_var=entry_module.app_var,
            models=tuple(collected_models),
            enums=tuple(collected_enums),
            traits=tuple(collected_traits),
            permissions=tuple(collected_permissions),
            functions=tuple(collected_functions),
            routes=tuple(resolved_routes),
            submodules=tuple(submodules),
            local_imports=entry_module.local_imports,
            imported_modules=tuple(sorted(imported_modules)),
            router_prefixes=tuple(router_prefixes.items()),
            router_includes=entry_module.router_includes,
            cors=entry_module.cors,
            uses_httpx=uses_httpx,
            uses_database=uses_database,
            uses_shared_state=uses_shared_state,
            uses_jwt=uses_jwt,
            uses_multipart=uses_multipart,
            uses_throttle=uses_throttle,
            uses_chrono=uses_chrono,
        )

    @staticmethod
    def _flatten_model_inheritance(module: ModuleIR) -> ModuleIR:
        """Copy inherited BaseModel fields onto child models in declaration order."""
        by_name: dict[str, ModelIR] = {model.name: model for model in module.models}
        resolved_cache: dict[str, ModelIR] = {}

        def resolve(name: str) -> ModelIR:
            if name in resolved_cache:
                return resolved_cache[name]
            model = by_name[name]
            if not model.base_models:
                resolved_cache[name] = model
                return model
            merged_fields: dict[str, FieldIR] = {}
            for base_name in model.base_models:
                if base_name not in by_name:
                    continue
                parent = resolve(base_name)
                for field in parent.fields:
                    merged_fields[field.name] = field
            for field in model.fields:
                merged_fields[field.name] = field
            flattened = replace(model, fields=tuple(merged_fields.values()))
            resolved_cache[name] = flattened
            return flattened

        flat_models = tuple(resolve(m.name) for m in module.models)
        flat_submodules = tuple(
            replace(sub, models=tuple(resolve(m.name) for m in sub.models))
            for sub in module.submodules
        )
        return replace(module, models=flat_models, submodules=flat_submodules)

    def build_file(
        self,
        source_path: Path,
        output_dir: Path,
        app_name: str | None = None,
        include_docker: bool = True,
        ca_cert_path: Path | None = None,
        db_backend: str = "sqlite",
        lockfile_path: Path | None = None,
        pyo3_mode: bool = False,
        distroless: bool = False,
        auditable: bool = False,
        infer_types: bool = False,
    ) -> BuildResult:
        """Compile a Python project into a Rust Cargo project, Dockerfile, or PyO3 extension."""
        module = self.check_file(source_path, infer_types=infer_types)
        generator = RustCodeGenerator(module, db_backend=db_backend, plugins=self._plugins)
        crate_name = app_name or source_path.stem

        if pyo3_mode:
            lib_rs = generator.generate_pyo3_lib_rs(crate_name)
            written = self._emitter.emit_pyo3(
                output_dir=output_dir,
                app_name=crate_name,
                lib_rs=lib_rs,
                features=generator.required_crates(),
            )
            return BuildResult(
                module=module,
                written_files=tuple(written),
                main_rs=lib_rs,
                submodule_files={},
            )

        main_rs = generator.generate_main_rs()
        submodule_files = generator.generate_submodules()
        migrations_sql = generator.generate_migrations_sql()
        ca_cert_pem = ca_cert_path.read_text(encoding="utf-8") if ca_cert_path is not None else None
        lockfile_content = (
            lockfile_path.read_text(encoding="utf-8") if lockfile_path is not None else None
        )
        written = self._emitter.emit(
            output_dir=output_dir,
            app_name=crate_name,
            main_rs=main_rs,
            submodule_files=submodule_files,
            features=generator.required_crates(),
            include_docker=include_docker,
            ca_cert_pem=ca_cert_pem,
            lockfile_content=lockfile_content,
            migrations_sql=migrations_sql,
            distroless=distroless,
            auditable=auditable,
        )
        return BuildResult(
            module=module,
            written_files=tuple(written),
            main_rs=main_rs,
            submodule_files=submodule_files,
        )
