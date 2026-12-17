"""Application service orchestrating PyCast check and build pipelines."""

from dataclasses import dataclass
from pathlib import Path

from pycast.application.parser import StrictPythonParser
from pycast.application.validator import ModuleValidator
from pycast.domain.ir import ModuleIR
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
        """Read, parse, and strictly type-check a Python source file."""
        resolved = source_path.resolve()
        source = resolved.read_text(encoding="utf-8")
        return self.check_source(source, file_path=str(resolved), module_name=resolved.stem)

    def build_file(
        self,
        source_path: Path,
        output_dir: Path,
        app_name: str | None = None,
        include_docker: bool = True,
    ) -> BuildResult:
        """Compile a Python file into a native Rust Cargo project and optional Dockerfile."""
        module = self.check_file(source_path)
        generator = RustCodeGenerator(module)
        main_rs = generator.generate_main_rs()
        crate_name = app_name or source_path.stem
        written = self._emitter.emit(
            output_dir=output_dir,
            app_name=crate_name,
            main_rs=main_rs,
            has_routes=bool(module.routes),
            include_docker=include_docker,
        )
        return BuildResult(module=module, written_files=tuple(written), main_rs=main_rs)
