"""Shared FastAPI + Pydantic benchmark app compiled both in Python and by PyCast."""

from fastapi import FastAPI
from pydantic import BaseModel, Field

app = FastAPI()


class ComputeRequest(BaseModel):
    """Benchmark input payload."""

    n: int = Field(..., ge=1, le=5000)
    label: str = Field(..., min_length=1, max_length=64)


class ComputeResponse(BaseModel):
    """Benchmark output payload."""

    label: str
    checksum: int


@app.post("/compute")
async def compute(payload: ComputeRequest) -> ComputeResponse:
    """Compute a deterministic CPU sum and return normalized JSON."""
    total: int = 0
    for i in range(payload.n):
        total += i * 3
    return ComputeResponse(label=payload.label.upper(), checksum=total)
