"""Command-line interface for the PyCast compiler (check, build, and run)."""

import argparse
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from pycast import __version__
from pycast.application.compiler import PyCastCompiler
from pycast.domain.errors import PyCastError
from pycast.infrastructure.project_emitter import sanitize_crate_name


def _add_common_build_flags(cmd: argparse.ArgumentParser) -> None:
    """Attach shared build/run options to an argparse subcommand."""
    cmd.add_argument("source", type=Path, help="Path to the Python source file.")
    cmd.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("dist/rust_app"),
        help="Target output directory for the generated Rust project.",
    )
    cmd.add_argument(
        "--name",
        type=str,
        default=None,
        help="Custom Cargo crate/binary name (defaults to source filename).",
    )
    cmd.add_argument(
        "--ca-cert",
        type=Path,
        default=None,
        help="Path to a PEM root CA certificate to trust inside the Docker builder.",
    )
    cmd.add_argument(
        "--db-backend",
        choices=("sqlite", "postgres"),
        default="sqlite",
        help="SQLx database backend when Database is used (default: sqlite).",
    )
    cmd.add_argument(
        "--lockfile",
        type=Path,
        default=None,
        help="Existing Cargo.lock to embed for reproducible --locked Docker builds.",
    )
    cmd.add_argument(
        "--distroless",
        action="store_true",
        help="Use gcr.io/distroless/cc-debian12:nonroot runtime image (~25 MB, no shell).",
    )
    cmd.add_argument(
        "--auditable",
        action="store_true",
        help="Build with cargo-auditable to embed CVE-scannable dependency metadata in ELF.",
    )
    cmd.add_argument(
        "--infer-types",
        action="store_true",
        help="Infer local variable types for unannotated assignments instead of failing strictly.",
    )


def _build_parser() -> argparse.ArgumentParser:
    """Create the root CLI argument parser with check, build, and run subcommands."""
    parser = argparse.ArgumentParser(
        prog="pycast",
        description=(
            "Compile strictly typed Python (FastAPI + Pydantic + DRF) "
            "to native Rust (Axum + Serde + SQLx)."
        ),
    )
    parser.add_argument("--version", action="version", version=f"pycast {__version__}")

    subparsers = parser.add_subparsers(dest="command", required=True)

    check_cmd = subparsers.add_parser(
        "check",
        help="Validate strict typing and Pydantic/FastAPI/DRF rules without generating files.",
    )
    check_cmd.add_argument("source", type=Path, help="Path to the Python source file.")
    check_cmd.add_argument(
        "--infer-types",
        action="store_true",
        help="Infer local variable types for unannotated assignments.",
    )

    build_cmd = subparsers.add_parser(
        "build",
        help="Compile a Python file into a Rust Cargo project, Dockerfile, or PyO3 extension.",
    )
    _add_common_build_flags(build_cmd)
    build_cmd.add_argument(
        "--no-docker",
        action="store_true",
        help="Skip generating Dockerfile and .dockerignore.",
    )
    build_cmd.add_argument(
        "--pyo3",
        action="store_true",
        help="Emit a PyO3 + Maturin native Rust extension importable by Python projects.",
    )

    run_cmd = subparsers.add_parser(
        "run",
        help="Compile to Rust, build Docker image, and run the container in one step.",
    )
    _add_common_build_flags(run_cmd)
    run_cmd.add_argument(
        "-p",
        "--port",
        type=int,
        default=8000,
        help="Host port mapped to container port 8000 (default: 8000).",
    )
    run_cmd.add_argument(
        "-e",
        "--env",
        action="append",
        default=[],
        help="Environment variable passed to container as KEY=VALUE (repeatable).",
    )
    return parser


def _validate_optional_file(path: Path | None, label: str) -> bool:
    """Print an error and return False if an optional file path does not exist."""
    if path is not None and not path.is_file():
        print(f"error: {label} file not found: {path}", file=sys.stderr)
        return False
    return True


def run_cli(argv: Sequence[str] | None = None) -> int:
    """Execute PyCast CLI and return a POSIX exit code."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    compiler = PyCastCompiler()

    source_path: Path = args.source
    if not source_path.is_file():
        print(f"error: source file not found: {source_path}", file=sys.stderr)
        return 1

    try:
        if args.command == "check":
            module = compiler.check_file(source_path, infer_types=args.infer_types)
            print(
                f"OK: {source_path} "
                f"({len(module.models)} models, "
                f"{len(module.functions)} functions, "
                f"{len(module.routes)} routes)"
            )
            return 0

        if args.command in {"build", "run"}:
            ca_cert: Path | None = args.ca_cert
            lockfile: Path | None = args.lockfile
            if not _validate_optional_file(ca_cert, "CA certificate"):
                return 1
            if not _validate_optional_file(lockfile, "Cargo.lock"):
                return 1

            is_run = args.command == "run"
            result = compiler.build_file(
                source_path=source_path,
                output_dir=args.output,
                app_name=args.name,
                include_docker=True if is_run else not args.no_docker,
                ca_cert_path=ca_cert,
                db_backend=args.db_backend,
                lockfile_path=lockfile,
                pyo3_mode=False if is_run else args.pyo3,
                distroless=args.distroless,
                auditable=args.auditable,
                infer_types=args.infer_types,
            )
            print(f"Built Rust project in {args.output.resolve()}:")
            for path in result.written_files:
                print(f"  - {path}")

            if not is_run:
                return 0

            tag = f"pycast-{sanitize_crate_name(args.name or source_path.stem)}"
            build_proc = subprocess.run(
                ["docker", "build", "-t", tag, str(args.output.resolve())],
                check=False,
            )
            if build_proc.returncode != 0:
                return build_proc.returncode

            docker_cmd = ["docker", "run", "--rm", "-p", f"{args.port}:8000"]
            for env_pair in args.env:
                docker_cmd.extend(["-e", env_pair])
            docker_cmd.append(tag)
            run_proc = subprocess.run(docker_cmd, check=False)
            return run_proc.returncode
    except PyCastError as exc:
        print(f"pycast error: {exc}", file=sys.stderr)
        return 1

    return 1


def main() -> None:
    """Console script entry point."""
    raise SystemExit(run_cli())
