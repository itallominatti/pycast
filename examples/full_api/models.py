"""Models, enums, inheritance, and shared state for full_api example."""

from enum import StrEnum

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings


class TaskStatus(StrEnum):
    """Lifecycle status of a task."""

    OPEN = "open"
    DONE = "done"


class ApiConfig(BaseSettings):
    """Environment-backed API configuration."""

    service_name: str = "pycast-full"


class CounterState(BaseModel):
    """In-memory thread-safe counter state."""

    total: int = 0


class TaskBase(BaseModel):
    """Shared base fields inherited by task schemas."""

    code: str = Field(..., pattern=r"^[A-Z]+-[0-9]+$")
    title: str = Field(..., min_length=2, max_length=100)


class TaskCreate(TaskBase):
    """Incoming payload inheriting TaskBase fields."""

    tags: list[str] = []


class TaskResponse(TaskBase):
    """Response model with status, normalized tags, and request metadata."""

    status: TaskStatus
    normalized_tags: list[str]
    request_count: int
    caller: str
    service: str
