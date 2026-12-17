"""Strict static type representation shared between parser, type checker, and codegen."""

from dataclasses import dataclass
from enum import Enum


class PrimitiveKind(Enum):
    """Supported primitive and standard-library scalar types mapped to native Rust types."""

    INT = "int"
    FLOAT = "float"
    STR = "str"
    BOOL = "bool"
    NONE = "None"
    UUID = "UUID"
    DATETIME = "datetime"
    DECIMAL = "Decimal"
    EMAIL_STR = "EmailStr"
    DATABASE = "Database"
    BACKGROUND_TASKS = "BackgroundTasks"
    UPLOAD_FILE = "UploadFile"


class PyType:
    """Base marker for all statically resolved PyCast types."""

    def to_rust(self) -> str:
        """Return the native Rust type expression."""
        raise NotImplementedError


@dataclass(frozen=True)
class PrimitiveType(PyType):
    """Primitive or stdlib scalar type."""

    kind: PrimitiveKind

    def to_rust(self) -> str:
        """Map primitive kind to its Rust equivalent."""
        mapping = {
            PrimitiveKind.INT: "i64",
            PrimitiveKind.FLOAT: "f64",
            PrimitiveKind.STR: "String",
            PrimitiveKind.BOOL: "bool",
            PrimitiveKind.NONE: "()",
            PrimitiveKind.UUID: "uuid::Uuid",
            PrimitiveKind.DATETIME: "chrono::DateTime<chrono::Utc>",
            PrimitiveKind.DECIMAL: "rust_decimal::Decimal",
            PrimitiveKind.EMAIL_STR: "String",
            PrimitiveKind.DATABASE: "sqlx::SqlitePool",
            PrimitiveKind.BACKGROUND_TASKS: "()",
            PrimitiveKind.UPLOAD_FILE: "Vec<u8>",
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
class SharedStateType(PyType):
    """Thread-safe shared mutable state equivalent to Arc<RwLock<T>>."""

    inner: PyType

    def to_rust(self) -> str:
        """Return Rust Arc<RwLock<T>>."""
        return f"std::sync::Arc<tokio::sync::RwLock<{self.inner.to_rust()}>>"


@dataclass(frozen=True)
class UnionType(PyType):
    """Untagged union type serialized via serde_json::Value when heterogeneous."""

    variants: tuple[PyType, ...]

    def to_rust(self) -> str:
        """Return serde_json::Value for heterogeneous unions."""
        return "serde_json::Value"


@dataclass(frozen=True)
class LiteralType(PyType):
    """Restricted set of allowed string literal values compiled to String + validation."""

    values: tuple[str, ...]

    def to_rust(self) -> str:
        """Return Rust String validated against allowed literal values."""
        return "String"


@dataclass(frozen=True)
class ExternalType(PyType):
    """Plugin-provided type mapped directly to a Rust crate type."""

    name: str
    rust_type: str

    def to_rust(self) -> str:
        """Return the plugin-mapped Rust type string."""
        return self.rust_type


@dataclass(frozen=True)
class ModelRefType(PyType):
    """Reference to a Pydantic BaseModel, BaseSettings, or Enum type."""

    name: str

    def to_rust(self) -> str:
        """Return the Rust struct or enum identifier."""
        return self.name
