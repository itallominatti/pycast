"""Tests for Django ORM QuerySets and enterprise plugins (Apple IAP, SES, Pillow, Excel, Cron)."""

from pathlib import Path

from pycast.application.compiler import PyCastCompiler


def test_django_orm_model_and_queryset_chains_compile_to_sqlx(tmp_path: Path) -> None:
    """Django models.Model + objects.filter/get/count/prefetch/order_by compile to SQLx."""
    source = """
from django.db import models
from django.urls import path
from rest_framework.decorators import api_view
from rest_framework.response import Response

class Patient(models.Model):
    id = models.BigAutoField()
    name = models.CharField(max_length=120)
    clinic = models.ForeignKey()

    class Meta:
        db_table = "med_patients"

@api_view(["GET"])
def list_patients(request, name: str) -> list[Patient]:
    rows: list[Patient] = (
        Patient.objects.filter(name=name)
        .select_related("clinic")
        .prefetch_related("notes")
        .order_by("-id")
    )
    return Response(rows)

@api_view(["GET"])
def get_patient(request, pk: int) -> Patient:
    row: Patient = Patient.objects.get(id=pk)
    return Response(row)

@api_view(["GET"])
def count_patients(request) -> int:
    total: int = Patient.objects.count()
    return Response(total)

urlpatterns = [
    path("patients/", list_patients),
    path("patients/<int:pk>/", get_patient),
    path("patients/count/", count_patients),
]
"""
    src = tmp_path / "orm_app.py"
    src.write_text(source, encoding="utf-8")
    out_dir = tmp_path / "orm_out"

    compiler = PyCastCompiler()
    result = compiler.build_file(
        src,
        out_dir,
        app_name="orm_app",
        db_backend="postgres",
        include_docker=False,
    )

    cargo = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    assert 'sqlx = { version = "0.8", features = ["runtime-tokio", "postgres"] }' in cargo

    main_rs = result.main_rs
    assert "pub struct Patient" in main_rs
    assert "sqlx::FromRow" in main_rs
    assert '"SELECT * FROM med_patients WHERE name = $1 ORDER BY id DESC"' in main_rs
    assert ".bind(name.clone())" in main_rs
    assert '"SELECT * FROM med_patients WHERE id = $1"' in main_rs
    assert '"SELECT COUNT(*) FROM med_patients"' in main_rs


def test_enterprise_plugins_unlock_and_compile_elite_med_stack(tmp_path: Path) -> None:
    """Apple IAP, SES, Storages, Spectacular, Filters, Pillow, OpenPyXL, APScheduler, nh3 work."""
    source = """
import PIL
import apscheduler
import appstoreserverlibrary
import django_filters
import django_ses
import drf_spectacular
import nh3
import openpyxl
import storages
from fastapi import FastAPI

app = FastAPI()

@app.post("/enterprise")
async def enterprise_flow(html: str, jws: str) -> str:
    safe_html: str = nh3.clean(html)
    verified: str = appstoreserverlibrary.verify_jws(jws, "root-cert")
    msg_id: str = django_ses.send_email("doc@example.com", "Report", safe_html)
    resized: str = PIL.resize("in.png", "out.png", 300, 300)
    xlsx: str = openpyxl.write_cell("report.xlsx", msg_id)
    cron: str = apscheduler.schedule_cron("0 0 * * * *")
    return f"{verified}|{resized}|{xlsx}|{cron}"
"""
    src = tmp_path / "ent_app.py"
    src.write_text(source, encoding="utf-8")
    out_dir = tmp_path / "ent_out"

    compiler = PyCastCompiler()
    result = compiler.build_file(src, out_dir, app_name="ent_app", include_docker=False)

    cargo = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    assert 'ammonia = "4"' in cargo
    assert 'aws-sdk-sesv2 = "1"' in cargo
    assert 'utoipa = { version = "5", features = ["axum_extras"] }' in cargo
    assert 'image = "0.25"' in cargo
    assert 'calamine = "0.26"' in cargo
    assert 'rust_xlsxwriter = "0.79"' in cargo
    assert 'tokio-cron-scheduler = "0.13"' in cargo
    assert 'x509-parser = "0.16"' in cargo
    assert "pycast_nh3_clean(" in result.main_rs
    assert "pycast_verify_apple_jws(" in result.main_rs
    assert "pycast_ses_send(" in result.main_rs
    assert "pycast_image_resize(" in result.main_rs
    assert "pycast_xlsx_write_cell(" in result.main_rs
    assert "pycast_schedule_cron(" in result.main_rs
