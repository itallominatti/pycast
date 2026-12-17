"""Tests for the PyCast extensible plugin system (Redis, DRF subset, custom plugins)."""

from pathlib import Path

from pycast.application.compiler import PyCastCompiler
from pycast.plugins.registry import PluginRegistry


def test_redis_plugin_compiles_redis_calls_and_cargo_dependency(tmp_path: Path) -> None:
    """Built-in RedisPlugin unlocks redis imports and emits Rust redis crate calls."""
    source = """
import redis
from redis import Redis
from fastapi import FastAPI

app = FastAPI()

@app.get("/cache/{key}")
async def read_cache(key: str) -> str | None:
    client: Redis = redis.from_url("redis://127.0.0.1/")
    client.set(key, "ok")
    val: str | None = client.get(key)
    return val
"""
    src = tmp_path / "redis_app.py"
    src.write_text(source, encoding="utf-8")
    out_dir = tmp_path / "redis_out"

    compiler = PyCastCompiler()
    result = compiler.build_file(src, out_dir, app_name="redis_app", include_docker=False)

    cargo = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    assert 'redis = "0.27"' in cargo
    assert "use redis::Commands;" in result.main_rs
    assert "pub fn pycast_redis_connect" in result.main_rs
    assert 'pycast_redis_connect("redis://127.0.0.1/".to_string())?' in result.main_rs
    assert 'client.set::<_, _, ()>(key.clone(), "ok".to_string())' in result.main_rs
    assert "client.get::<_, Option<String>>(key.clone())" in result.main_rs


def test_drf_subset_plugin_accepts_serializer_and_response(tmp_path: Path) -> None:
    """Built-in DrfSubsetPlugin compiles strict DRF Serializer and Response()."""
    source = """
from fastapi import FastAPI
from rest_framework.response import Response
from rest_framework.serializers import Serializer

app = FastAPI()

class PatientSerializer(Serializer):
    id: int
    full_name: str

@app.get("/patients/{patient_id}")
async def get_patient(patient_id: int) -> PatientSerializer:
    patient: PatientSerializer = PatientSerializer(id=patient_id, full_name="Ada")
    return Response(patient)
"""
    src = tmp_path / "drf_app.py"
    src.write_text(source, encoding="utf-8")
    out_dir = tmp_path / "drf_out"

    compiler = PyCastCompiler()
    result = compiler.build_file(src, out_dir, app_name="drf_app", include_docker=False)

    assert "pub struct PatientSerializer" in result.main_rs
    assert "return Ok(Json(patient.clone()));" in result.main_rs


def test_custom_third_party_plugin_extends_compiler_without_core_changes(tmp_path: Path) -> None:
    """Registering a custom plugin maps a brand-new Python library to a Rust crate."""

    class S3DemoPlugin:
        """Minimal custom plugin mapping boto3.put_object to aws-sdk-s3."""

        @property
        def name(self) -> str:
            """Plugin name."""
            return "s3_demo"

        @property
        def handled_modules(self) -> frozenset[str]:
            """Unlock boto3."""
            return frozenset({"boto3"})

        def cargo_dependencies(self) -> dict[str, str]:
            """Add aws-sdk-s3 crate."""
            return {"aws-sdk-s3": '"1"'}

        def rust_imports(self) -> tuple[str, ...]:
            """No extra imports."""
            return ()

        def rust_helpers(self) -> str:
            """No extra helpers."""
            return ""

        def map_type(self, type_name: str) -> str | None:
            """No custom types."""
            return None

        def map_call(self, callee: str, args: list[str]) -> str | None:
            """Map boto3.upload(bucket, key)."""
            if callee == "boto3.upload" and len(args) == 2:
                return f"format!(\"s3://{{}}/{{}}\", {args[0]}, {args[1]})"
            return None

        def map_method_call(
            self,
            receiver: str,
            receiver_type: str | None,
            method: str,
            args: list[str],
        ) -> str | None:
            """No custom methods."""
            return None

    registry = PluginRegistry.with_builtins()
    registry.register(S3DemoPlugin())

    source = """
import boto3
from fastapi import FastAPI

app = FastAPI()

@app.post("/s3")
async def upload_key(bucket: str, key: str) -> str:
    uri: str = boto3.upload(bucket, key)
    return uri
"""
    src = tmp_path / "s3_app.py"
    src.write_text(source, encoding="utf-8")
    out_dir = tmp_path / "s3_out"

    compiler = PyCastCompiler(plugins=registry)
    result = compiler.build_file(src, out_dir, app_name="s3_app", include_docker=False)

    cargo = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    assert 'aws-sdk-s3 = "1"' in cargo
    assert 'format!("s3://{}/{}", bucket.clone(), key.clone())' in result.main_rs
