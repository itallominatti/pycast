"""Example strictly typed FastAPI + Pydantic service compilable with PyCast."""

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI()


class UserCreate(BaseModel):
    """Incoming payload for creating a user."""

    name: str = Field(..., min_length=2, max_length=80)
    age: int = Field(..., ge=18, le=130)
    bio: str | None = None


class UserResponse(BaseModel):
    """Serialized user representation."""

    id: int
    name: str
    age: int
    bio: str | None = None
    greeting: str


def build_greeting(name: str, age: int) -> str:
    """Build a deterministic welcome message."""
    return f"Hello, {name}! Age verified: {age}"


@app.get("/health")
async def health_check() -> str:
    """Return service health status."""
    return "ok"


@app.get("/users/{user_id}")
async def get_user(user_id: int, include_bio: bool = False) -> UserResponse:
    """Fetch a sample user by numeric identifier."""
    if user_id <= 0:
        raise HTTPException(status_code=404, detail="User not found")
    greeting: str = build_greeting("Ada Lovelace", 36)
    bio_value: str | None = None
    if include_bio:
        bio_value = "First computer programmer"
    return UserResponse(
        id=user_id,
        name="Ada Lovelace",
        age=36,
        bio=bio_value,
        greeting=greeting,
    )


@app.post("/users", status_code=201)
async def create_user(payload: UserCreate) -> UserResponse:
    """Validate and return a newly created user."""
    greeting: str = build_greeting(payload.name, payload.age)
    return UserResponse(
        id=1,
        name=payload.name,
        age=payload.age,
        bio=payload.bio,
        greeting=greeting,
    )
