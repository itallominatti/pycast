"""Strict static type representation shared between parser and codegen."""

from dataclasses import dataclass
from enum import Enum


class PrimitiveKind(Enum):
    """Supported primitive Python types mapped to native Rust types."""

    INT = "int"
    FLOAT = "float"
    STR = "str"
    BOOL = "bool"
    NONE = "None"


class PyType:
    """Base marker for all statically resolved PyCast types."""

    def to_rust(self) -> str:
        """Return the native Rust type expression."""
        raise NotImplementedError


@dataclass(frozen=True)
class PrimitiveType(PyType):
    """Primitive scalar type."""

    kind: PrimitiveKind

    def to_rust(self) -> str:
        """Map primitive kind to its Rust equivalent."""
        mapping = {
            PrimitiveKind.INT: "i64",
            PrimitiveKind.FLOAT: "f64",
            PrimitiveKind.STR: "String",
            PrimitiveKind.BOOL: "bool",
            PrimitiveKind.NONE: "()",
        }
        return mapping[self.kind]


@dataclass(frozen=True)
class OptionalType(PyType):
    """Nullable type equivalent to Rust Option<T>."""

    inner: PyType

    def to_rust(self) -> str:
        """Return Rust Option<T>."""
        return f"Option<{self.inner.to_rust()}>"


@dataclass(frozen=True)
class ListType(PyType):
    """Homogeneous list type equivalent to Rust Vec<T>."""

    element: PyType

    def to_rust(self) -> str:
        """Return Rust Vec<T>."""
        return f"Vec<{self.element.to_rust()}>"


@dataclass(frozen=True)
class DictType(PyType):
    """Typed dictionary equivalent to Rust HashMap<K, V>."""

    key: PyType
    value: PyType

    def to_rust(self) -> str:
        """Return Rust HashMap<K, V>."""
        return f"HashMap<{self.key.to_rust()}, {self.value.to_rust()}>"


@dataclass(frozen=True)
class ModelRefType(PyType):
    """Reference to a Pydantic BaseModel struct."""

    name: str

    def to_rust(self) -> str:
        """Return the Rust struct identifier."""
        return self.name
