"""Entry point combining strict CORS and APIRouter inclusion."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from tasks_router import router

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://example.com"],
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["content-type", "x-caller"],
)

app.include_router(router, prefix="/api/v1")
