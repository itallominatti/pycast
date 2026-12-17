"""Plugin protocol (Port) for adding Python-to-Rust library adapters to PyCast."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class PluginContext:
    """Metadata passed to plugins during Rust code generation."""

    module_name: str
    active_imports: frozenset[str]


class PyCastPlugin(Protocol):
    """Contract implemented by every Python-library-to-Rust-crate adapter."""

    @property
    def name(self) -> str:
        """Unique human-readable plugin identifier."""
        ...

    @property
    def handled_modules(self) -> frozenset[str]:
        """Top-level Python module names unlocked by this plugin."""
        ...

    def cargo_dependencies(self) -> dict[str, str]:
        """Return Cargo.toml dependency entries (crate_name -> version/spec)."""
        ...

    def rust_imports(self) -> tuple[str, ...]:
        """Return Rust 'use ...;' statements required when this plugin is active."""
        ...

    def rust_helpers(self) -> str:
        """Return optional Rust helper functions or structs emitted into main.rs."""
        ...

    def map_type(self, type_name: str) -> str | None:
        """Map a Python type name owned by this plugin to a Rust type string."""
        ...

    def map_call(self, callee: str, args: list[str]) -> str | None:
        """Translate a function/constructor call to Rust, or return None if unhandled."""
        ...

    def map_method_call(
        self,
        receiver: str,
        receiver_type: str | None,
        method: str,
        args: list[str],
    ) -> str | None:
        """Translate a method call on a plugin-owned receiver to Rust, or return None."""
        ...
