"""Tests for Phase 3 features: APIRouter, PATCH, Header, Enum, inheritance, SQLx, expressions."""

from pathlib import Path

import pytest

from pycast.application.compiler import PyCastCompiler
from pycast.domain.errors import TypeCheckError, ValidationError


def test_compiles_full_api_multifile_with_router_state_db_and_strict_cors(tmp_path: Path) -> None:
    """Full showcase API emits multi-module Rust, strict CORS, regex, SQLx, and SharedState."""
    entry = Path(__file__).resolve().parent.parent / "examples" / "full_api" / "app.py"
    out_dir = tmp_path / "full_api_rs"

    compiler = PyCastCompiler()
    result = compiler.build_file(source_path=entry, output_dir=out_dir, app_name="full_api")

    cargo_toml = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    assert 'regex = "1"' in cargo_toml
    assert 'sqlx = { version = "0.8", features = ["runtime-tokio", "sqlite"] }' in cargo_toml
    assert 'tower-http = { version = "0.5", features = ["cors"] }' in cargo_toml

    assert (out_dir / "src" / "models.rs").is_file()
    assert (out_dir / "src" / "tasks_router.rs").is_file()

    models_rs = (out_dir / "src" / "models.rs").read_text(encoding="utf-8")
    assert "pub enum TaskStatus" in models_rs
    assert 'regex::Regex::new("^[A-Z]+-[0-9]+$")' in models_rs
    assert "pub struct TaskCreate" in models_rs
    assert "pub code: String," in models_rs

    main_rs = result.main_rs
    assert '.route("/api/v1/tasks", post(create_task))' in main_rs
    assert '.route("/api/v1/tasks/:task_id", patch(transition_task))' in main_rs
    assert '.route("/api/v1/tasks/db-ping", get(db_ping))' in main_rs
    assert 'HeaderValue::from_static("https://example.com")' in main_rs
    assert "Method::PATCH" in main_rs
    assert "headers.get(\"x-caller\")" in main_rs
    assert "sqlx::SqlitePool::connect" in main_rs
    assert "tokio::sync::RwLock<CounterState>" in main_rs


def test_expression_type_checker_rejects_int_plus_str() -> None:
    """ExpressionTypeChecker catches incompatible binary operations before rustc."""
    source = """
def broken(a: int, b: str) -> int:
    result: int = a + b
    return result
"""
    compiler = PyCastCompiler()
    with pytest.raises(TypeCheckError, match="Incompatible operand types for '\\+'"):
        compiler.check_source(source)


def test_expression_type_checker_rejects_mismatched_return_type() -> None:
    """ExpressionTypeChecker catches returning str from an int-annotated function."""
    source = """
def wrong_return() -> int:
    return "not-an-int"
"""
    compiler = PyCastCompiler()
    with pytest.raises(TypeCheckError, match="does not match declared return type 'i64'"):
        compiler.check_source(source)


def test_supports_uuid_datetime_decimal_union_and_httpx(tmp_path: Path) -> None:
    """Compiler supports UUID, datetime, Decimal, Union, and httpx.get -> reqwest."""
    source = """
from datetime import datetime
from decimal import Decimal
from uuid import UUID
import httpx
from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI()

class Invoice(BaseModel):
    id: UUID
    created_at: datetime
    amount: Decimal
    meta: int | str

@app.get("/fetch")
async def fetch_remote(url: str) -> str:
    body: str = await httpx.get(url)
    return body
"""
    src_file = tmp_path / "ext_app.py"
    src_file.write_text(source, encoding="utf-8")
    out_dir = tmp_path / "ext_out"

    compiler = PyCastCompiler()
    result = compiler.build_file(src_file, out_dir, app_name="ext_app", include_docker=False)

    cargo = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    assert 'uuid = { version = "1", features = ["v4", "serde"] }' in cargo
    assert 'chrono = { version = "0.4", features = ["serde"] }' in cargo
    assert 'rust_decimal = { version = "1", features = ["serde-with-str"] }' in cargo
    assert 'reqwest = { version = "0.12", features = ["json"] }' in cargo
    assert "reqwest::get(url.clone()).await" in result.main_rs


def test_rejects_cyclic_depends_chain() -> None:
    """Validator detects and rejects circular Depends() provider chains."""
    source = """
from fastapi import Depends

def dep_a(b: str = Depends(dep_b)) -> str:
    return b

def dep_b(a: str = Depends(dep_a)) -> str:
    return a
"""
    compiler = PyCastCompiler()
    with pytest.raises(ValidationError, match="Cyclic Depends\\(\\) chain"):
        compiler.check_source(source)
