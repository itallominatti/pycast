"""Tests for DRF v2 features: DefaultRouter, @action, Throttling, request.*, ModelViewSet."""

from pathlib import Path

from pycast.application.compiler import PyCastCompiler


def test_compiles_drf_v2_router_actions_throttle_request_and_modelviewset(tmp_path: Path) -> None:
    """DRF v2 showcase compiles DefaultRouter, @action, 429 throttle, request.*, and SQLx CRUD."""
    entry = Path(__file__).resolve().parent.parent / "examples" / "drf_v2_api" / "views.py"
    out_dir = tmp_path / "drf_v2_out"

    compiler = PyCastCompiler()
    result = compiler.build_file(entry, out_dir, app_name="drf_v2_api", include_docker=False)

    main_rs = result.main_rs
    assert "pub fn pycast_check_throttle" in main_rs
    assert 'pycast_check_throttle(&pycast_state.throttle, "inspect_request", 2)?;' in main_rs
    assert "Query(__req_query): Query<HashMap<String, String>>" in main_rs
    assert "let __req_meta: HashMap<String, String>" in main_rs
    assert "let __req_user: String" in main_rs
    assert "pub fn get_label(&self) -> String" in main_rs
    assert '.route("/api/inspect", get(inspect_request))' in main_rs
    assert '.route("/doctors", get(doctorviewset_list))' in main_rs
    assert '.route("/doctors/:pk/archive", post(doctorviewset_archive_doctor))' in main_rs
    assert '.route("/doctors/summary", get(doctorviewset_summary))' in main_rs
    assert '.route("/patients", get(patientmodelviewset_list))' in main_rs
    assert (
        '.route("/patients/:pk", get(patientmodelviewset_retrieve)'
        ".delete(patientmodelviewset_destroy))" in main_rs
    )
    assert "sqlx::query_as::<_, PatientRowSerializer>" in main_rs
