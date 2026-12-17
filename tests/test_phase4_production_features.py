"""Tests for Phase 4 production features: parameterized SQL, Postgres, JWT, Multipart, Lockfile."""

from pathlib import Path

from pycast.application.compiler import PyCastCompiler
from pycast.cli import run_cli


def test_parameterized_sql_postgres_and_from_row(tmp_path: Path) -> None:
    """Parameterized SQLx queries emit .bind(...) and PostgreSQL PgPool when configured."""
    source = """
from fastapi import FastAPI
from pydantic import BaseModel
from pycast.runtime import Database

app = FastAPI()

class UserRow(BaseModel):
    id: int
    name: str

@app.get("/users/{name}")
async def find_users(name: str, db: Database) -> list[UserRow]:
    rows: list[UserRow] = await db.fetch_all_as(
        UserRow,
        "SELECT id, name FROM users WHERE name = $1",
        [name],
    )
    return rows
"""
    src = tmp_path / "pg_app.py"
    src.write_text(source, encoding="utf-8")
    out_dir = tmp_path / "pg_out"

    compiler = PyCastCompiler()
    result = compiler.build_file(
        src,
        out_dir,
        app_name="pg_app",
        db_backend="postgres",
        include_docker=False,
    )

    cargo = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    assert 'sqlx = { version = "0.8", features = ["runtime-tokio", "postgres"] }' in cargo
    assert "sqlx::PgPool::connect" in result.main_rs
    assert "sqlx::FromRow" in result.main_rs
    assert "sqlx::query_as::<_, UserRow>" in result.main_rs
    assert ".bind(name.clone())" in result.main_rs


def test_jwt_cookie_background_tasks_upload_and_depends_with_header(tmp_path: Path) -> None:
    """Auth, Cookie, BackgroundTasks, UploadFile, and Header-aware Depends compile to Rust."""
    source = """
from fastapi import BackgroundTasks, Cookie, Depends, FastAPI, Header, UploadFile
from pycast.runtime import verify_jwt

app = FastAPI()

def log_event(subject: str) -> str:
    return subject.upper()

def current_subject(authorization: str = Header(..., alias="Authorization")) -> str:
    return verify_jwt(authorization, "super-secret")

@app.post("/upload")
async def upload_doc(
    file: UploadFile,
    bg: BackgroundTasks,
    session_id: str | None = Cookie(default=None),
    subject: str = Depends(current_subject),
) -> int:
    bg.add_task(log_event, subject)
    return len(file)
"""
    src = tmp_path / "auth_app.py"
    src.write_text(source, encoding="utf-8")
    out_dir = tmp_path / "auth_out"

    compiler = PyCastCompiler()
    result = compiler.build_file(src, out_dir, app_name="auth_app", include_docker=False)

    cargo = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    assert 'axum = { version = "0.7", features = ["multipart"] }' in cargo
    assert 'jsonwebtoken = "9"' in cargo
    assert "pub fn pycast_verify_jwt" in result.main_rs
    assert "axum::extract::Multipart" in result.main_rs
    assert "tokio::spawn(async move" in result.main_rs
    assert 'headers.get("cookie")' in result.main_rs
    assert 'headers.get("authorization")' in result.main_rs


def test_email_literal_field_validator_dict_comp_try_and_builtins(tmp_path: Path) -> None:
    """EmailStr, Literal, @field_validator, dict comp, try/except, and sum/min/max/sorted work."""
    source = """
from typing import Literal
from fastapi import FastAPI
from pydantic import BaseModel, EmailStr, field_validator

app = FastAPI()

class Account(BaseModel):
    email: EmailStr
    role: Literal["admin", "member"]

    @field_validator("email")
    def normalize_email(cls, v: str) -> str:
        return v.strip().lower()

@app.post("/stats")
async def stats(account: Account) -> int:
    nums: list[int] = [3, 1, 2]
    ordered: list[int] = sorted(nums)
    total: int = sum(ordered) + min(ordered) + max(ordered)
    mapping: dict[int, int] = {n: n * 2 for n in ordered}
    try:
        total += len(mapping)
    except Exception:
        total = 0
    return total
"""
    src = tmp_path / "adv_app.py"
    src.write_text(source, encoding="utf-8")
    out_dir = tmp_path / "adv_out"

    compiler = PyCastCompiler()
    result = compiler.build_file(src, out_dir, app_name="adv_app", include_docker=False)

    assert "re_email_email" in result.main_rs
    assert '["admin", "member"].contains(&self.role.as_str())' in result.main_rs
    assert "validate_account_normalize_email" in result.main_rs
    assert ".collect::<HashMap<_, _>>()" in result.main_rs
    assert "let __try_res: Result<(), AppError>" in result.main_rs
    assert ".iter().copied().sum::<i64>()" in result.main_rs
    assert "__s.sort()" in result.main_rs


def test_qualified_submodule_exports_and_lockfile_in_dockerfile(tmp_path: Path) -> None:
    """Submodules emit explicit pub use lists and --lockfile enables --locked Docker builds."""
    entry = Path(__file__).resolve().parent.parent / "examples" / "modular_api" / "app.py"
    fake_lock = tmp_path / "Cargo.lock"
    fake_lock.write_text("version = 3\n", encoding="utf-8")
    out_dir = tmp_path / "locked_out"

    exit_code = run_cli(
        [
            "build",
            str(entry),
            "-o",
            str(out_dir),
            "--lockfile",
            str(fake_lock),
        ]
    )
    assert exit_code == 0
    assert (out_dir / "Cargo.lock").is_file()

    main_rs = (out_dir / "src" / "main.rs").read_text(encoding="utf-8")
    assert "pub use config::{AppSettings};" in main_rs
    assert "pub use schemas::{InfoResponse, OrderCreate, OrderResponse};" in main_rs

    dockerfile = (out_dir / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY Cargo.toml Cargo.lock ./" in dockerfile
    assert "RUN cargo build --release --locked" in dockerfile
