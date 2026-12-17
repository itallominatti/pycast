"""Tests for Phase 2 features: multi-file imports, BaseSettings, Depends, and CORS."""

from pathlib import Path

import pytest

from pycast.application.compiler import PyCastCompiler
from pycast.domain.errors import ValidationError


def test_compiles_multifile_modular_api_with_settings_depends_and_cors(tmp_path: Path) -> None:
    """Multi-file FastAPI app compiles BaseSettings, Depends, and CORSMiddleware to Rust."""
    entry = Path(__file__).resolve().parent.parent / "examples" / "modular_api" / "app.py"
    out_dir = tmp_path / "modular_api_rs"

    compiler = PyCastCompiler()
    result = compiler.build_file(source_path=entry, output_dir=out_dir, app_name="modular_api")

    cargo_toml = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    assert 'tower-http = { version = "0.5", features = ["cors"] }' in cargo_toml

    assert (out_dir / "src" / "config.rs").is_file()
    assert (out_dir / "src" / "schemas.rs").is_file()
    config_rs = (out_dir / "src" / "config.rs").read_text(encoding="utf-8")
    main_rs = result.main_rs

    assert "pub mod config;" in main_rs
    assert "pub mod schemas;" in main_rs
    assert "use tower_http::cors::{Any, CorsLayer};" in main_rs
    assert "pub struct AppSettings" in config_rs
    assert "pub fn from_env() -> Self" in config_rs
    assert 'std::env::var("APP_ENV")' in config_rs
    assert 'std::env::var("MAX_ITEMS")' in config_rs
    assert "return AppSettings::from_env();" in main_rs
    assert "let settings: AppSettings = get_settings();" in main_rs
    assert "CorsLayer::new()" in main_rs


def test_rejects_depends_with_unknown_provider() -> None:
    """Validator rejects Depends(...) pointing to an undefined function."""
    source = """
from fastapi import Depends, FastAPI

app = FastAPI()

@app.get("/test")
async def test_route(token: str = Depends(missing_provider)) -> str:
    return token
"""
    compiler = PyCastCompiler()
    with pytest.raises(ValidationError, match="is not a defined function"):
        compiler.check_source(source)


def test_rejects_depends_with_mismatched_return_type() -> None:
    """Validator rejects Depends(...) when provider return type differs from parameter type."""
    source = """
from fastapi import Depends, FastAPI

app = FastAPI()

def get_count() -> int:
    return 42

@app.get("/test")
async def test_route(count: str = Depends(get_count)) -> str:
    return count
"""
    compiler = PyCastCompiler()
    with pytest.raises(ValidationError, match="expects 'String' but 'get_count' returns 'i64'"):
        compiler.check_source(source)
