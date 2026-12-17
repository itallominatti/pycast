"""Multi-file FastAPI example using BaseSettings, Depends, and CORSMiddleware."""

from config import AppSettings
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from schemas import InfoResponse, OrderCreate, OrderResponse

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_settings() -> AppSettings:
    """Provide environment-backed application settings."""
    return AppSettings()


@app.get("/info")
async def get_info(settings: AppSettings = Depends(get_settings)) -> InfoResponse:
    """Return runtime environment settings."""
    return InfoResponse(env=settings.app_env, max_items=settings.max_items)


@app.post("/orders", status_code=201)
async def create_order(
    payload: OrderCreate,
    settings: AppSettings = Depends(get_settings),
) -> OrderResponse:
    """Validate order quantity against environment limit and return confirmation."""
    if payload.quantity > settings.max_items:
        raise HTTPException(status_code=400, detail="Quantity exceeds max_items limit")
    return OrderResponse(
        sku=payload.sku,
        quantity=payload.quantity,
        env=settings.app_env,
    )
