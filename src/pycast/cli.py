"""Command-line interface for the PyCast compiler."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from pycast import __version__
from pycast.application.compiler import PyCastCompiler
from pycast.domain.errors import PyCastError


def _build_parser() -> argparse.ArgumentParser:
    """Create the root CLI argument parser with check and build subcommands."""
    parser = argparse.ArgumentParser(
        prog="pycast",
        description=(
            "Compile strictly typed Python (FastAPI + Pydantic) "
            "to native Rust (Axum + Serde)."
        ),
    )
    parser.add_argument("--version", action="version", version=f"pycast {__version__}")

    subparsers = parser.add_subparsers(dest="command", required=True)

    check_cmd = subparsers.add_parser(
        "check",
        help="Validate strict typing and Pydantic/FastAPI rules without generating files.",
    )
    check_cmd.add_argument("source", type=Path, help="Path to the Python source file.")

    build_cmd = subparsers.add_parser(
        "build",
        help="Compile a Python file into a Rust Cargo project and optional Dockerfile.",
    )
    build_cmd.add_argument("source", type=Path, help="Path to the Python source file.")
    build_cmd.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("dist/rust_app"),
        help="Target output directory for the generated Rust project.",
    )
    build_cmd.add_argument(
        "--name",
        type=str,
        default=None,
        help="Custom Cargo crate/binary name (defaults to source filename).",
    )
    build_cmd.add_argument(
        "--no-docker",
        action="store_true",
        help="Skip generating Dockerfile and .dockerignore.",
    )
    build_cmd.add_argument(
        "--ca-cert",
        type=Path,
        default=None,
        help="Path to a PEM root CA certificate to trust inside the Docker builder.",
    )
    build_cmd.add_argument(
        "--db-backend",
        choices=("sqlite", "postgres"),
        default="sqlite",
        help="SQLx database backend when Database is used (default: sqlite).",
    )
    build_cmd.add_argument(
        "--lockfile",
        type=Path,
        default=None,
        help="Existing Cargo.lock to embed for reproducible --locked Docker builds.",
    )
    build_cmd.add_argument(
        "--pyo3",
        action="store_true",
        help="Emit a PyO3 + Maturin native Rust extension importable by Python projects.",
    )
    return parser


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
            module = compiler.check_file(source_path)
            print(
                f"OK: {source_path} "
                f"({len(module.models)} models, "
                f"{len(module.functions)} functions, "
                f"{len(module.routes)} routes)"
            )
            return 0

        if args.command == "build":
            ca_cert: Path | None = args.ca_cert
            if ca_cert is not None and not ca_cert.is_file():
                print(f"error: CA certificate file not found: {ca_cert}", file=sys.stderr)
                return 1
            lockfile: Path | None = args.lockfile
            if lockfile is not None and not lockfile.is_file():
                print(f"error: Cargo.lock file not found: {lockfile}", file=sys.stderr)
                return 1
            result = compiler.build_file(
                source_path=source_path,
                output_dir=args.output,
                app_name=args.name,
                include_docker=not args.no_docker,
                ca_cert_path=ca_cert,
                db_backend=args.db_backend,
                lockfile_path=lockfile,
                pyo3_mode=args.pyo3,
            )
            print(f"Built Rust project in {args.output.resolve()}:")
            for path in result.written_files:
                print(f"  - {path}")
            return 0
    except PyCastError as exc:
        print(f"pycast error: {exc}", file=sys.stderr)
        return 1

    return 1


def main() -> None:
    """Console script entry point."""
    raise SystemExit(run_cli())
