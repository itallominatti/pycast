"""Domain exceptions for PyCast compilation failures."""

from dataclasses import dataclass


@dataclass(frozen=True)
class SourceLocation:
    """Exact source code position for diagnostics."""

    file_path: str
    line: int
    column: int

    def format(self) -> str:
        """Return human-readable location string."""
        return f"{self.file_path}:{self.line}:{self.column}"


class PyCastError(Exception):
    """Base domain exception for all PyCast compiler errors."""

    def __init__(self, message: str, location: SourceLocation | None = None) -> None:
        """Initialize error with message and optional source location."""
        self.message = message
        self.location = location
        formatted = f"{location.format()}: {message}" if location else message
        super().__init__(formatted)


class TypeCheckError(PyCastError):
    """Raised when Python source violates PyCast strict typing rules."""


class UnsupportedSyntaxError(PyCastError):
    """Raised when Python source uses dynamic or unsupported constructs."""


class ValidationError(PyCastError):
    """Raised when semantic cross-checks on the IR fail."""


class PathSecurityError(PyCastError):
    """Raised when an emitted file path escapes the target output directory."""
