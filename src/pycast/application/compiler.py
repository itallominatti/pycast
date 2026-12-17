"""Application service orchestrating PyCast check and build pipelines."""

from dataclasses import dataclass
from pathlib import Path

from pycast.application.parser import StrictPythonParser
from pycast.application.validator import ModuleValidator
from pycast.domain.ir import FunctionIR, ModelIR, ModuleIR
from pycast.infrastructure.project_emitter import RustProjectEmitter
from pycast.infrastructure.rust_codegen import RustCodeGenerator


@dataclass(frozen=True)
class BuildResult:
    """Outcome of compiling a Python source file to a Rust project."""

    module: ModuleIR
    written_files: tuple[Path, ...]
    main_rs: str


class PyCastCompiler:
    """High-level compiler facade coordinating parsing, validation, and Rust emission."""

    def __init__(self) -> None:
        """Initialize validator and emitter collaborators."""
        self._validator = ModuleValidator()
        self._emitter = RustProjectEmitter()

    def check_source(
        self,
        source: str,
        file_path: str = "<memory>",
        module_name: str = "app",
    ) -> ModuleIR:
        """Parse and validate Python source text without writing files."""
        parser = StrictPythonParser(file_path=file_path)
        module = parser.parse(source, module_name=module_name)
        self._validator.validate(module)
        return module

    def check_file(self, source_path: Path) -> ModuleIR:
        """Read, parse (including local module imports), and validate a Python project."""
        resolved = source_path.resolve()
        base_dir = resolved.parent
        visited: set[Path] = set()
        merged = self._load_module_graph(resolved, base_dir, visited)
        self._validator.validate(merged)
        return merged

    def _load_module_graph(
        self,
        entry_path: Path,
        base_dir: Path,
        visited: set[Path],
    ) -> ModuleIR:
        """Recursively parse entry module and its local Python dependencies."""
        visited.add(entry_path)
        source = entry_path.read_text(encoding="utf-8")
        parser = StrictPythonParser(file_path=str(entry_path), base_dir=base_dir)
        entry_module = parser.parse(source, module_name=entry_path.stem)

        collected_models: list[ModelIR] = []
        collected_functions: list[FunctionIR] = []

        for dotted_name in entry_module.local_imports:
            dep_path = (base_dir.joinpath(*dotted_name.split("."))).with_suffix(".py").resolve()
            if dep_path in visited:
                continue
            dep_module = self._load_module_graph(dep_path, base_dir, visited)
            collected_models.extend(dep_module.models)
            collected_functions.extend(dep_module.functions)

        collected_models.extend(entry_module.models)
        collected_functions.extend(entry_module.functions)

        return ModuleIR(
            name=entry_module.name,
            app_var=entry_module.app_var,
            models=tuple(collected_models),
            functions=tuple(collected_functions),
            routes=entry_module.routes,
            local_imports=entry_module.local_imports,
            cors=entry_module.cors,
        )

    def build_file(
        self,
        source_path: Path,
        output_dir: Path,
        app_name: str | None = None,
        include_docker: bool = True,
        ca_cert_path: Path | None = None,
    ) -> BuildResult:
        """Compile a Python file into a native Rust Cargo project and optional Dockerfile."""
        module = self.check_file(source_path)
        generator = RustCodeGenerator(module)
        main_rs = generator.generate_main_rs()
        crate_name = app_name or source_path.stem
        ca_cert_pem = ca_cert_path.read_text(encoding="utf-8") if ca_cert_path is not None else None
        written = self._emitter.emit(
            output_dir=output_dir,
            app_name=crate_name,
            main_rs=main_rs,
            has_routes=bool(module.routes),
            has_cors=module.cors is not None,
            include_docker=include_docker,
            ca_cert_pem=ca_cert_pem,
        )
        return BuildResult(module=module, written_files=tuple(written), main_rs=main_rs)
