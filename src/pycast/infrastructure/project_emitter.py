"""Emits a complete multi-module Cargo + Docker Rust project safely to disk."""

import re
from dataclasses import dataclass
from pathlib import Path

from pycast.domain.errors import PathSecurityError


@dataclass(frozen=True)
class CargoFeatures:
    """Feature flags determining which crates are emitted in Cargo.toml."""

    has_routes: bool = False
    has_cors: bool = False
    has_uuid: bool = False
    has_datetime: bool = False
    has_decimal: bool = False
    has_regex: bool = False
    has_httpx: bool = False
    has_database: bool = False
    db_backend: str = "sqlite"
    has_jwt: bool = False
    has_multipart: bool = False
    extra_deps: tuple[tuple[str, str], ...] = ()


def sanitize_crate_name(raw_name: str) -> str:
    """Normalize an application name into a valid Cargo package identifier."""
    lowered = raw_name.lower()
    cleaned = re.sub(r"[^a-z0-9_]+", "_", lowered).strip("_")
    if not cleaned or not cleaned[0].isalpha():
        return f"pycast_{cleaned or 'app'}"
    return cleaned


class RustProjectEmitter:
    """Writes Cargo.toml, src/main.rs, Rust submodules, Dockerfile, and .dockerignore safely."""

    def emit(
        self,
        output_dir: Path,
        app_name: str,
        main_rs: str,
        submodule_files: dict[str, str] | None = None,
        features: CargoFeatures | None = None,
        include_docker: bool = True,
        ca_cert_pem: str | None = None,
        lockfile_content: str | None = None,
        migrations_sql: str | None = None,
        distroless: bool = False,
        auditable: bool = False,
    ) -> list[Path]:
        """Emit all generated Rust project artifacts and return written paths."""
        crate_name = sanitize_crate_name(app_name)
        resolved_root = output_dir.resolve()
        resolved_root.mkdir(parents=True, exist_ok=True)
        crate_features = features or CargoFeatures()

        written: list[Path] = []
        written.append(
            self._safe_write(
                resolved_root,
                Path("Cargo.toml"),
                self._cargo_toml(crate_name, crate_features),
            )
        )
        has_lockfile = False
        if lockfile_content is not None:
            written.append(
                self._safe_write(
                    resolved_root,
                    Path("Cargo.lock"),
                    lockfile_content,
                )
            )
            has_lockfile = True
        elif (resolved_root / "Cargo.lock").is_file():
            has_lockfile = True

        written.append(
            self._safe_write(
                resolved_root,
                Path("src") / "main.rs",
                main_rs,
            )
        )
        if submodule_files:
            for mod_name, mod_code in submodule_files.items():
                written.append(
                    self._safe_write(
                        resolved_root,
                        Path("src") / f"{mod_name}.rs",
                        mod_code,
                    )
                )
        if migrations_sql is not None:
            written.append(
                self._safe_write(
                    resolved_root,
                    Path("migrations") / "0001_initial.sql",
                    migrations_sql,
                )
            )
        if include_docker:
            has_custom_ca = ca_cert_pem is not None
            if ca_cert_pem is not None:
                written.append(
                    self._safe_write(
                        resolved_root,
                        Path("custom-ca.crt"),
                        ca_cert_pem,
                    )
                )
            written.append(
                self._safe_write(
                    resolved_root,
                    Path("Dockerfile"),
                    self._dockerfile(
                        crate_name,
                        has_custom_ca=has_custom_ca,
                        has_lockfile=has_lockfile,
                        distroless=distroless,
                        auditable=auditable,
                    ),
                )
            )
            written.append(
                self._safe_write(
                    resolved_root,
                    Path(".dockerignore"),
                    self._dockerignore(),
                )
            )
        return written

    def emit_pyo3(
        self,
        output_dir: Path,
        app_name: str,
        lib_rs: str,
        features: CargoFeatures | None = None,
    ) -> list[Path]:
        """Emit a PyO3 + Maturin native Rust extension crate importable by Python."""
        crate_name = sanitize_crate_name(app_name)
        resolved_root = output_dir.resolve()
        resolved_root.mkdir(parents=True, exist_ok=True)
        crate_features = features or CargoFeatures()

        deps = ['pyo3 = { version = "0.22", features = ["extension-module"] }']
        for dep_name, dep_spec in crate_features.extra_deps:
            deps.append(f"{dep_name} = {dep_spec}")

        cargo_toml = (
            "[package]\n"
            f'name = "{crate_name}"\n'
            'version = "0.1.0"\n'
            'edition = "2021"\n\n'
            "[lib]\n"
            f'name = "{crate_name}"\n'
            'crate-type = ["cdylib"]\n\n'
            "[dependencies]\n"
            + "\n".join(deps)
            + "\n"
        )
        pyproject = (
            "[build-system]\n"
            'requires = ["maturin>=1.7,<2.0"]\n'
            'build-backend = "maturin"\n\n'
            "[project]\n"
            f'name = "{crate_name}"\n'
            'version = "0.1.0"\n'
            'requires-python = ">=3.11"\n'
        )
        return [
            self._safe_write(resolved_root, Path("Cargo.toml"), cargo_toml),
            self._safe_write(resolved_root, Path("pyproject.toml"), pyproject),
            self._safe_write(resolved_root, Path("src") / "lib.rs", lib_rs),
        ]

    @staticmethod
    def _safe_write(root: Path, relative_path: Path, content: str) -> Path:
        """Write file ensuring target path cannot escape output root."""
        target = (root / relative_path).resolve()
        try:
            target.relative_to(root)
        except ValueError as exc:
            raise PathSecurityError(
                f"Refusing to write outside output directory: '{relative_path}'"
            ) from exc
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target

    @staticmethod
    def _cargo_toml(crate_name: str, features: CargoFeatures) -> str:
        """Build Cargo.toml with only the crates required by the compiled Python project."""
        deps = [
            'serde = { version = "1", features = ["derive"] }',
            'serde_json = "1"',
        ]
        if features.has_routes:
            axum_dep = (
                'axum = { version = "0.7", features = ["multipart"] }'
                if features.has_multipart
                else 'axum = "0.7"'
            )
            deps.insert(0, axum_dep)
            deps.insert(1, 'tokio = { version = "1", features = ["full"] }')
        if features.has_cors:
            deps.append('tower-http = { version = "0.5", features = ["cors"] }')
        if features.has_uuid:
            deps.append('uuid = { version = "1", features = ["v4", "serde"] }')
        if features.has_datetime:
            deps.append('chrono = { version = "0.4", features = ["serde"] }')
        if features.has_decimal:
            deps.append('rust_decimal = { version = "1", features = ["serde-with-str"] }')
        if features.has_regex:
            deps.append('regex = "1"')
        if features.has_httpx:
            deps.append('reqwest = { version = "0.12", features = ["json"] }')
        if features.has_jwt:
            deps.append('jsonwebtoken = "9"')
        if features.has_database:
            backend = "postgres" if features.db_backend == "postgres" else "sqlite"
            deps.append(f'sqlx = {{ version = "0.8", features = ["runtime-tokio", "{backend}"] }}')
        for crate_name_dep, crate_spec in features.extra_deps:
            deps.append(f"{crate_name_dep} = {crate_spec}")

        deps_block = "\n".join(deps)
        return (
            "[package]\n"
            f'name = "{crate_name}"\n'
            'version = "0.1.0"\n'
            'edition = "2021"\n\n'
            "[dependencies]\n"
            f"{deps_block}\n"
        )

    @staticmethod
    def _dockerfile(
        crate_name: str,
        has_custom_ca: bool = False,
        has_lockfile: bool = False,
        distroless: bool = False,
        auditable: bool = False,
    ) -> str:
        """Build a multi-stage Dockerfile with optional distroless runtime and cargo-auditable."""
        ca_steps = ""
        if has_custom_ca:
            ca_steps = (
                "COPY custom-ca.crt /usr/local/share/ca-certificates/custom-ca.crt\n"
                "RUN update-ca-certificates\n"
                'ENV SSL_CERT_FILE="/etc/ssl/certs/ca-certificates.crt"\n'
                'ENV CARGO_HTTP_CAINFO="/etc/ssl/certs/ca-certificates.crt"\n'
            )
        audit_install = (
            "RUN cargo install --locked cargo-auditable\n" if auditable else ""
        )
        copy_cargo = "COPY Cargo.toml Cargo.lock ./\n" if has_lockfile else "COPY Cargo.toml ./\n"
        cargo_prefix = "cargo auditable build" if auditable else "cargo build"
        locked_flag = " --locked" if has_lockfile else ""
        build_cmd = f"RUN {cargo_prefix} --release{locked_flag}\n\n"

        copy_bin = (
            f"COPY --from=builder /app/target/release/{crate_name} "
            f"/usr/local/bin/{crate_name}\n"
        )
        if distroless:
            runtime_stage = (
                "FROM gcr.io/distroless/cc-debian12:nonroot AS runtime\n"
                f"{copy_bin}"
                "EXPOSE 8000\n"
                'ENV PORT="8000"\n'
                f'ENTRYPOINT ["/usr/local/bin/{crate_name}"]\n'
            )
        else:
            runtime_stage = (
                "FROM debian:bookworm-slim AS runtime\n"
                "RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates "
                "&& rm -rf /var/lib/apt/lists/*\n"
                f"{copy_bin}"
                "EXPOSE 8000\n"
                'ENV PORT="8000"\n'
                f'CMD ["/usr/local/bin/{crate_name}"]\n'
            )

        return (
            "FROM rust:1-slim-bookworm AS builder\n"
            "WORKDIR /app\n"
            f"{ca_steps}"
            f"{audit_install}"
            f"{copy_cargo}"
            "COPY src ./src\n"
            f"{build_cmd}"
            f"{runtime_stage}"
        )

    @staticmethod
    def _dockerignore() -> str:
        """Build .dockerignore excluding Cargo build artifacts."""
        return "target/\n**/*.rs.bk\n"
