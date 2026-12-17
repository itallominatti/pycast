"""Integration tests for Rust code generation, project emission, security, and CLI."""

from pathlib import Path

import pytest

from pycast.application.compiler import PyCastCompiler
from pycast.cli import run_cli
from pycast.domain.errors import PathSecurityError
from pycast.infrastructure.project_emitter import RustProjectEmitter, sanitize_crate_name


def test_compiles_example_users_api_to_rust_and_docker(tmp_path: Path) -> None:
    """End-to-end compilation of examples/users_api/app.py produces valid Rust project files."""
    example_path = Path(__file__).resolve().parent.parent / "examples" / "users_api" / "app.py"
    output_dir = tmp_path / "users_api_rs"

    compiler = PyCastCompiler()
    result = compiler.build_file(
        source_path=example_path,
        output_dir=output_dir,
        app_name="users_api",
    )

    assert (output_dir / "Cargo.toml").is_file()
    assert (output_dir / "src" / "main.rs").is_file()
    assert (output_dir / "Dockerfile").is_file()
    assert (output_dir / ".dockerignore").is_file()

    main_rs = result.main_rs
    assert "pub struct UserCreate" in main_rs
    assert "pub struct UserResponse" in main_rs
    assert "if self.name.chars().count() < 2" in main_rs
    assert "if !(self.age >= 18)" in main_rs
    assert '.route("/users/:user_id", get(get_user))' in main_rs
    assert '.route("/users", post(create_user))' in main_rs
    assert "payload.validate()?;" in main_rs
    assert 'bio_value = Some("First computer programmer".to_string());' in main_rs
    assert "bio: bio_value.clone()" in main_rs

    dockerfile = (output_dir / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM rust:1-slim-bookworm AS builder" in dockerfile
    assert "FROM debian:bookworm-slim AS runtime" in dockerfile
    assert "/usr/local/bin/users_api" in dockerfile


def test_escapes_string_literals_against_code_injection() -> None:
    """String literals containing quotes and newlines are safely escaped in Rust output."""
    source = '''
from fastapi import FastAPI
app = FastAPI()

@app.get("/escape")
async def escape_test() -> str:
    return "hello \\"world\\"\\n; std::process::exit(1);"
'''
    compiler = PyCastCompiler()
    module = compiler.check_source(source)
    from pycast.infrastructure.rust_codegen import RustCodeGenerator

    rust_code = RustCodeGenerator(module).generate_main_rs()
    expected = 'return Ok(Json("hello \\"world\\"\\n; std::process::exit(1);".to_string()));'
    assert expected in rust_code


def test_emitter_blocks_path_traversal(tmp_path: Path) -> None:
    """Project emitter refuses to write outside the resolved output directory."""
    with pytest.raises(PathSecurityError):
        RustProjectEmitter._safe_write(tmp_path, Path("../escaped.rs"), "fn main() {}")


def test_sanitize_crate_name_handles_invalid_prefixes_and_symbols() -> None:
    """Cargo crate name sanitization produces valid lowercase identifiers."""
    assert sanitize_crate_name("My-API Service!") == "my_api_service"
    assert sanitize_crate_name("123app") == "pycast_123app"


def test_cli_check_and_build_commands(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """CLI returns exit code 0 for valid apps and 1 for invalid apps or missing files."""
    example_path = Path(__file__).resolve().parent.parent / "examples" / "users_api" / "app.py"
    out_dir = tmp_path / "cli_out"

    assert run_cli(["check", str(example_path)]) == 0
    captured = capsys.readouterr()
    assert "2 models" in captured.out
    assert "3 routes" in captured.out

    assert run_cli(["build", str(example_path), "-o", str(out_dir), "--no-docker"]) == 0
    assert (out_dir / "Cargo.toml").is_file()
    assert not (out_dir / "Dockerfile").exists()

    bad_file = tmp_path / "bad.py"
    bad_file.write_text("def untyped(x):\n    return x\n", encoding="utf-8")
    assert run_cli(["check", str(bad_file)]) == 1
    assert "missing a return type annotation" in capsys.readouterr().err

    assert run_cli(["check", str(tmp_path / "nonexistent.py")]) == 1


def test_cli_build_with_custom_ca_cert(tmp_path: Path) -> None:
    """CLI embeds a custom PEM root CA into the generated Docker builder stage."""
    example_path = Path(__file__).resolve().parent.parent / "examples" / "users_api" / "app.py"
    fake_ca = tmp_path / "corp.crt"
    fake_ca.write_text(
        "-----BEGIN CERTIFICATE-----\nTEST\n-----END CERTIFICATE-----\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "ca_out"

    assert run_cli(["build", str(example_path), "-o", str(out_dir), "--ca-cert", str(fake_ca)]) == 0
    assert (out_dir / "custom-ca.crt").is_file()
    dockerfile = (out_dir / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY custom-ca.crt /usr/local/share/ca-certificates/custom-ca.crt" in dockerfile
    assert "RUN update-ca-certificates" in dockerfile
    assert 'ENV CARGO_HTTP_CAINFO="/etc/ssl/certs/ca-certificates.crt"' in dockerfile
