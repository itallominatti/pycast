"""Pydantic request and response schemas for modular_api example."""

from pydantic import BaseModel, Field


class InfoResponse(BaseModel):
    """Service info payload exposing environment settings."""

    env: str
    max_items: int


class OrderCreate(BaseModel):
    """Incoming order creation payload."""

    sku: str = Field(..., min_length=3, max_length=32)
    quantity: int = Field(..., ge=1, le=100)


class OrderResponse(BaseModel):
    """Confirmed order response."""

    sku: str
    quantity: int
    env: str
