# PyCast

**PyCast** is a strict typed Python (**FastAPI + Pydantic**) to native **Rust (Axum + Tokio + Serde)** compiler.

Instead of trying to emulate Python's dynamic runtime, PyCast enforces **100% static typing** at compile time — rejecting untyped variables, missing return types, `Any`, and dynamic builtins (`eval`, `exec`, `getattr`, etc.) — and compiles your models, validation constraints, and FastAPI routes directly into a standalone Rust binary + multi-stage Docker image.

## Features

- **Strict Type Checker**: Fails fast with `file:line:col` diagnostics if any parameter, return type, model field, or local variable lacks a concrete type annotation, or uses `Any` / dynamic Python constructs.
- **Pydantic `BaseModel` & `BaseSettings` → Rust `struct` + `serde`**:
  - Supports `int`, `float`, `str`, `bool`, `Optional[T]` / `T | None`, `list[T]`, `dict[K, V]`, nested models, and default values.
  - Compiles `Field(gt=..., ge=..., lt=..., le=..., min_length=..., max_length=...)` constraints into native Rust `validate()` methods returning HTTP `422`.
  - Compiles `BaseSettings` subclasses into `from_env()` loaders reading typed environment variables via `std::env::var`.
- **FastAPI → Axum 0.7 + Tokio**:
  - Compiles `@app.get`, `@app.post`, `@app.put`, `@app.delete` routes, path parameters, query parameters, JSON body models, custom `status_code`, and `HTTPException`.
  - Supports dependency injection via `Depends(...)` with compile-time provider return-type checking.
  - Supports `CORSMiddleware` compiled to `tower-http`'s `CorsLayer`.
- **Multi-File Projects**:
  - Automatically resolves and compiles local project module imports (`config.py`, `schemas.py`, etc.) into a single Rust binary.
- **Zero-Python Docker Output**:
  - Emits `Cargo.toml`, `src/main.rs`, `Dockerfile` (multi-stage `rust:1-slim-bookworm` → `debian:bookworm-slim`), and `.dockerignore`.

## Quickstart

```bash
pip install -e ".[dev]"

pycast check examples/users_api/app.py
pycast build examples/users_api/app.py -o dist/users_api --name users_api
```

Build and run the compiled native Rust API with Docker:

```bash
docker build -t users-api dist/users_api
docker run --rm -p 8000:8000 users-api
```

## Development

```bash
ruff check src tests
mypy src tests
pytest
```
