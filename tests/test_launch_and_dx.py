"""Tests for launch & DX features: --distroless, --auditable, and pycast run."""

import subprocess
from pathlib import Path

import pytest

from pycast.cli import run_cli


def test_distroless_and_auditable_dockerfile_generation(tmp_path: Path) -> None:
    """--distroless and --auditable emit distroless nonroot stage and cargo-auditable."""
    example = Path(__file__).resolve().parent.parent / "examples" / "users_api" / "app.py"
    out_dir = tmp_path / "distroless_out"

    exit_code = run_cli(
        [
            "build",
            str(example),
            "-o",
            str(out_dir),
            "--name",
            "users_api",
            "--distroless",
            "--auditable",
        ]
    )
    assert exit_code == 0

    dockerfile = (out_dir / "Dockerfile").read_text(encoding="utf-8")
    assert "RUN cargo install --locked cargo-auditable" in dockerfile
    assert "RUN cargo auditable build --release" in dockerfile
    assert "FROM gcr.io/distroless/cc-debian12:nonroot AS runtime" in dockerfile
    assert 'ENTRYPOINT ["/usr/local/bin/users_api"]' in dockerfile


def test_pycast_run_builds_and_invokes_docker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """pycast run compiles the app and invokes docker build + docker run with port/env."""
    example = Path(__file__).resolve().parent.parent / "examples" / "users_api" / "app.py"
    out_dir = tmp_path / "run_out"
    invoked: list[list[str]] = []

    def fake_run(cmd: list[str], check: bool = False) -> subprocess.CompletedProcess[str]:
        invoked.append(cmd)
        return subprocess.CompletedProcess(args=cmd, returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    exit_code = run_cli(
        [
            "run",
            str(example),
            "-o",
            str(out_dir),
            "--name",
            "demo_api",
            "--distroless",
            "-p",
            "9000",
            "-e",
            "APP_ENV=prod",
        ]
    )
    assert exit_code == 0
    assert len(invoked) == 2
    assert invoked[0][:3] == ["docker", "build", "-t"]
    assert invoked[0][3] == "pycast-demo_api"
    assert invoked[1] == [
        "docker",
        "run",
        "--rm",
        "-p",
        "9000:8000",
        "-e",
        "APP_ENV=prod",
        "pycast-demo_api",
    ]
