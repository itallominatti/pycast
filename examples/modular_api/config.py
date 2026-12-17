"""Environment-backed application configuration for modular_api example."""

from pydantic_settings import BaseSettings


class AppSettings(BaseSettings):
    """Typed settings loaded from environment variables in compiled Rust."""

    app_env: str = "production"
    max_items: int = 50
