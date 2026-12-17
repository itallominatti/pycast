"""Tests for Blocks 2 & 3: ecosystem plugins, DRF pagination/search/perms, OOP, and --pyo3."""

from pathlib import Path

from pycast.application.compiler import PyCastCompiler
from pycast.cli import run_cli
from pycast.plugins.registry import PluginRegistry


def test_builtin_ecosystem_plugins_boto3_pandas_sqlalchemy_celery(tmp_path: Path) -> None:
    """Built-in Boto3, Pandas, SQLAlchemy, and Celery plugins map to native Rust crates."""
    source = """
import boto3
import celery
import pandas
from pandas import DataFrame
from sqlalchemy import Session, text
from fastapi import FastAPI

app = FastAPI()

@app.post("/pipeline")
async def run_pipeline(path: str, session: Session) -> int:
    uri: str = boto3.s3_put("my-bucket", "data.csv", "a,b")
    msg_id: str = boto3.sqs_send("https://sqs.local/q", uri)
    celery.send_task("process_csv", msg_id)
    df: DataFrame = pandas.read_csv(path)
    affected: int = session.execute(text("DELETE FROM temp"))
    return df.height() + affected
"""
    src = tmp_path / "eco_app.py"
    src.write_text(source, encoding="utf-8")
    out_dir = tmp_path / "eco_out"

    compiler = PyCastCompiler()
    result = compiler.build_file(src, out_dir, app_name="eco_app", include_docker=False)

    cargo = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    assert 'aws-sdk-s3 = "1"' in cargo
    assert 'aws-sdk-sqs = "1"' in cargo
    assert 'polars = { version = "0.43", features = ["lazy", "csv"] }' in cargo
    assert 'lapin = "2"' in cargo
    assert "pycast_s3_put(" in result.main_rs
    assert "pycast_sqs_send(" in result.main_rs
    assert "pycast_celery_publish(" in result.main_rs
    assert "pycast_read_csv(" in result.main_rs


def test_drf_pagination_search_ordering_and_custom_permission(tmp_path: Path) -> None:
    """DRF PaginatedResponse, SearchFilter, OrderingFilter, and BasePermission compile cleanly."""
    source = """
from rest_framework import serializers
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import BasePermission
from rest_framework.routers import DefaultRouter
from rest_framework.viewsets import ModelViewSet

class SmallPages(PageNumberPagination):
    page_size = 5

class IsAdminOnly(BasePermission):
    def has_permission(self, request) -> bool:
        return request.user == "admin"

class ArticleSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    title = serializers.CharField()

class ArticleViewSet(ModelViewSet):
    serializer_class = ArticleSerializer
    table_name = "articles"
    pagination_class = SmallPages
    permission_classes = [IsAdminOnly]
    search_fields = ["title"]
    ordering_fields = ["id"]

router = DefaultRouter()
router.register("articles", ArticleViewSet)
urlpatterns = router.urls
"""
    src = tmp_path / "drf_adv.py"
    src.write_text(source, encoding="utf-8")
    out_dir = tmp_path / "drf_adv_out"

    compiler = PyCastCompiler()
    result = compiler.build_file(src, out_dir, app_name="drf_adv", include_docker=False)

    main_rs = result.main_rs
    assert "pub struct PaginatedResponse<T>" in main_rs
    assert "Result<Json<PaginatedResponse<ArticleSerializer>>, AppError>" in main_rs
    assert "fn perm_isadminonly(__req_user: String) -> bool" in main_rs
    assert "if !perm_isadminonly(__req_user.clone())" in main_rs
    assert "StatusCode::FORBIDDEN" in main_rs
    assert "SELECT * FROM articles WHERE title LIKE $1 ORDER BY id" in main_rs


def test_dataclass_oop_methods_and_pyo3_extension_build(tmp_path: Path) -> None:
    """@dataclass and typed OOP methods compile to a PyO3 + Maturin native extension."""
    source = """
from dataclasses import dataclass

@dataclass
class ScoreCalculator:
    weight: int

    def weighted(self, score: int) -> int:
        return score * self.weight

def fast_sum(n: int) -> int:
    total: int = 0
    for i in range(n):
        total += i
    return total
"""
    src = tmp_path / "domain_math.py"
    src.write_text(source, encoding="utf-8")
    out_dir = tmp_path / "pyo3_out"

    exit_code = run_cli(["build", str(src), "-o", str(out_dir), "--name", "elite_core", "--pyo3"])
    assert exit_code == 0

    cargo = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    pyproject = (out_dir / "pyproject.toml").read_text(encoding="utf-8")
    lib_rs = (out_dir / "src" / "lib.rs").read_text(encoding="utf-8")

    assert 'crate-type = ["cdylib"]' in cargo
    assert 'pyo3 = { version = "0.22", features = ["extension-module"] }' in cargo
    assert 'build-backend = "maturin"' in pyproject
    assert "#[pyclass(get_all, set_all)]" in lib_rs
    assert "pub struct ScoreCalculator" in lib_rs
    assert "#[pymethods]" in lib_rs
    assert "pub fn weighted(&self, score: i64) -> i64" in lib_rs
    assert "#[pyfunction]" in lib_rs
    assert "pub fn fast_sum(n: i64) -> i64" in lib_rs
    assert "fn elite_core(m: &Bound<'_, PyModule>) -> PyResult<()>" in lib_rs


def test_plugin_registry_entry_points_discovery_runs_safely() -> None:
    """PluginRegistry.with_builtins() discovers entry_points without failing when none exist."""
    registry = PluginRegistry.with_builtins(discover_entry_points=True)
    allowed = registry.allowed_modules()
    expected = {"redis", "django", "rest_framework", "boto3", "pandas", "sqlalchemy", "celery"}
    assert expected.issubset(allowed)
