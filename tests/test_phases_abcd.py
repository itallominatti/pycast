"""Tests for generic Phases A, B, C, and D: stdlib, traits, with/tx, ORM writes, Django infra."""

from pathlib import Path

from pycast.application.compiler import PyCastCompiler
from pycast.cli import run_cli


def test_phase_a_stdlib_decorators_kwonly_and_functional_exprs(tmp_path: Path) -> None:
    """StdlibPlugin, @property/@staticmethod, kw-only args, lambda, genexp, setcomp compile."""
    source = """
import json
import logging
import math
import os
import re
import unicodedata
from dataclasses import dataclass
from fastapi import FastAPI

app = FastAPI()

@dataclass
class Formatter:
    prefix: str

    @property
    def label(self) -> str:
        return self.prefix.upper()

    @staticmethod
    def sqrt_val(x: int) -> float:
        return math.sqrt(x)

def compute_kw(a: int, *, factor: int = 2) -> int:
    return a * factor

@app.get("/stdlib")
async def use_stdlib(raw: str) -> str:
    logging.info(raw)
    norm: str = unicodedata.normalize("NFC", raw)
    cleaned: str = re.sub("x", "y", norm)
    env_val: str = os.getenv("APP_TAG", "dev")
    encoded: str = json.dumps(cleaned)
    nums: list[int] = [1, 2, 3]
    doubled: list[int] = (n * 2 for n in nums if n > 1)
    unique_nums: list[int] = {n for n in nums}
    fn_val: int = compute_kw(len(doubled) + len(unique_nums), factor=3)
    return f"{env_val}:{encoded}:{fn_val}"
"""
    src = tmp_path / "phase_a.py"
    src.write_text(source, encoding="utf-8")
    out_dir = tmp_path / "phase_a_out"

    compiler = PyCastCompiler()
    result = compiler.build_file(src, out_dir, app_name="phase_a", include_docker=False)

    cargo = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    assert 'tracing = "0.1"' in cargo
    assert 'unicode-normalization = "0.1"' in cargo
    assert "pub fn label(&self) -> String" in result.main_rs
    assert "pub fn sqrt_val(x: i64) -> f64" in result.main_rs
    assert "tracing::info!" in result.main_rs
    assert ".nfc().collect::<String>()" in result.main_rs
    assert ".collect::<std::collections::HashSet<_>>()" in result.main_rs


def test_phase_b_abc_traits_with_atomic_typed_try_and_infer_types(tmp_path: Path) -> None:
    """ABC -> Rust trait, with transaction.atomic(), typed try/except, and --infer-types work."""
    source = """
from abc import ABC, abstractmethod
from django.db import transaction
from fastapi import FastAPI

app = FastAPI()

class GreeterPort(ABC):
    @abstractmethod
    def greet(self, name: str) -> str:
        ...

class SimpleGreeter(GreeterPort):
    prefix: str

    def greet(self, name: str) -> str:
        return f"{self.prefix} {name}"

@app.post("/tx")
async def run_tx(name: str) -> str:
    label = "ok"
    with transaction.atomic():
        try:
            label = f"saved:{name}"
        except ValueError as err:
            label = "fallback"
    return label
"""
    src = tmp_path / "phase_b.py"
    src.write_text(source, encoding="utf-8")
    out_dir = tmp_path / "phase_b_out"

    exit_code = run_cli(["build", str(src), "-o", str(out_dir), "--no-docker", "--infer-types"])
    assert exit_code == 0

    main_rs = (out_dir / "src" / "main.rs").read_text(encoding="utf-8")
    assert "pub trait GreeterPort" in main_rs
    assert "impl GreeterPort for SimpleGreeter" in main_rs
    assert "let mut __tx = __pycast_db.begin().await" in main_rs
    assert "__tx.commit().await" in main_rs
    assert "if let Err(err) = __try_res" in main_rs


def test_phase_c_and_d_full_orm_writes_settings_timezone_extend_schema_and_command(
    tmp_path: Path,
) -> None:
    """ORM writes/projections, settings, timezone.now(), @extend_schema, and BaseCommand work."""
    source = """
from datetime import datetime
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import models
from django.db.models import Sum
from django.http import JsonResponse
from django.urls import path
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import api_view

class Order(models.Model):
    id = models.BigAutoField()
    status = models.CharField(max_length=32)
    amount = models.IntegerField()

    class Meta:
        db_table = "orders"

class SyncCommand(BaseCommand):
    def handle(self) -> int:
        deleted: int = Order.objects.filter(status="stale").delete()
        return deleted

@extend_schema(summary="Create and query orders")
@api_view(["POST"])
def manage_order(request, amount: int) -> Order:
    env: str = settings.APP_ENV
    now: datetime = timezone.now()
    created: Order = Order.objects.create(status=env, amount=amount)
    has_any: bool = Order.objects.exclude(status="cancelled").exists()
    first_row: Order | None = (
        Order.objects.filter(status=env).distinct().select_for_update().first()
    )
    total_amt: int = Order.objects.aggregate(total=Sum("amount"))
    updated: int = Order.objects.filter(id=created.id).update(amount=total_amt)
    return JsonResponse(created)

urlpatterns = [
    path("orders/", manage_order),
]
"""
    src = tmp_path / "phase_cd.py"
    src.write_text(source, encoding="utf-8")
    out_dir = tmp_path / "phase_cd_out"

    compiler = PyCastCompiler()
    result = compiler.build_file(
        src,
        out_dir,
        app_name="phase_cd",
        db_backend="postgres",
        include_docker=False,
    )

    cargo = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    assert 'chrono = { version = "0.4", features = ["serde"] }' in cargo

    main_rs = result.main_rs
    assert "fn synccommand_handle()" in main_rs
    assert 'std::env::var(&"APP_ENV".to_string())' in main_rs
    assert "chrono::Utc::now()" in main_rs
    assert "INSERT INTO orders (status, amount) VALUES ($1, $2) RETURNING *" in main_rs
    assert "SELECT EXISTS(SELECT 1 FROM orders WHERE NOT (status = $1))" in main_rs
    assert "SELECT DISTINCT * FROM orders WHERE status = $1 LIMIT 1 FOR UPDATE" in main_rs
    assert "SELECT SUM(amount) FROM orders" in main_rs
    assert "UPDATE orders SET amount = $1 WHERE id = $2" in main_rs
    assert "DELETE FROM orders WHERE status = $1" in main_rs
