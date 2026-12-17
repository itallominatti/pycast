"""Tests for the comprehensive Django REST Framework (DRF) plugin."""

from pathlib import Path

from pycast.application.compiler import PyCastCompiler


def test_compiles_pure_drf_api_with_serializers_views_viewsets_and_auth(tmp_path: Path) -> None:
    """Pure DRF app compiles Serializers, @api_view, APIView, ViewSet, and JWT auth to Rust."""
    entry = Path(__file__).resolve().parent.parent / "examples" / "drf_api" / "views.py"
    out_dir = tmp_path / "drf_out"

    compiler = PyCastCompiler()
    result = compiler.build_file(entry, out_dir, app_name="drf_api", include_docker=False)

    cargo = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    assert 'jsonwebtoken = "9"' in cargo
    assert 'regex = "1"' in cargo

    main_rs = result.main_rs
    assert "pub struct PatientSerializer" in main_rs
    assert "re_email_email" in main_rs
    assert "if self.name.chars().count() < 2" in main_rs
    assert "if !(self.age >= 0)" in main_rs
    assert '.route("/api/health", get(health_view))' in main_rs
    assert '.route("/api/protected", get(protected_ping))' in main_rs
    assert '.route("/api/patients", get(patientapiview_get).post(patientapiview_post))' in main_rs
    assert '.route("/api/notes", get(noteviewset_list))' in main_rs
    assert '.route("/api/notes/:pk", get(noteviewset_retrieve))' in main_rs
    assert "pycast_verify_jwt(__auth_raw.to_string(), __jwt_secret)?;" in main_rs
    assert "StatusCode::from_u16(404)" in main_rs
    assert "StatusCode::from_u16(400)" in main_rs
    assert "StatusCode::from_u16(201)" in main_rs


def test_django_path_converters_compile_to_axum_params(tmp_path: Path) -> None:
    """Django <int:id> and <str:slug> URL converters map cleanly to Axum :id/:slug."""
    source = """
from django.urls import path
from rest_framework.decorators import api_view
from rest_framework.response import Response

@api_view(["GET"])
def item_detail(request, item_id: int, slug: str) -> str:
    return Response(f"{item_id}-{slug}")

urlpatterns = [
    path("catalog/<int:item_id>/<str:slug>/", item_detail),
]
"""
    src = tmp_path / "urls_app.py"
    src.write_text(source, encoding="utf-8")
    out_dir = tmp_path / "urls_out"

    compiler = PyCastCompiler()
    result = compiler.build_file(src, out_dir, app_name="urls_app", include_docker=False)

    assert '.route("/catalog/:item_id/:slug", get(item_detail))' in result.main_rs
    assert "Path((item_id, slug)): Path<(i64, String)>" in result.main_rs
