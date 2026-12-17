"""Emits a complete Cargo + Docker Rust project safely to disk."""

import re
from pathlib import Path

from pycast.domain.errors import PathSecurityError


def sanitize_crate_name(raw_name: str) -> str:
    """Normalize an application name into a valid Cargo package identifier."""
    lowered = raw_name.lower()
    cleaned = re.sub(r"[^a-z0-9_]+", "_", lowered).strip("_")
    if not cleaned or not cleaned[0].isalpha():
        return f"pycast_{cleaned or 'app'}"
    return cleaned


class RustProjectEmitter:
    """Writes Cargo.toml, src/main.rs, Dockerfile, and .dockerignore to an output directory."""

    def emit(
        self,
        output_dir: Path,
        app_name: str,
        main_rs: str,
        has_routes: bool,
        has_cors: bool = False,
        include_docker: bool = True,
        ca_cert_pem: str | None = None,
    ) -> list[Path]:
        """Emit all generated Rust project artifacts and return written paths."""
        crate_name = sanitize_crate_name(app_name)
        resolved_root = output_dir.resolve()
        resolved_root.mkdir(parents=True, exist_ok=True)

        written: list[Path] = []
        written.append(
            self._safe_write(
                resolved_root,
                Path("Cargo.toml"),
                self._cargo_toml(crate_name, has_routes, has_cors),
            )
        )
        written.append(
            self._safe_write(
                resolved_root,
                Path("src") / "main.rs",
                main_rs,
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
                    self._dockerfile(crate_name, has_custom_ca=has_custom_ca),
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
    def _cargo_toml(crate_name: str, has_routes: bool, has_cors: bool = False) -> str:
        """Build Cargo.toml with Axum, Tokio, Serde, and optional tower-http dependencies."""
        deps = [
            'serde = { version = "1", features = ["derive"] }',
            'serde_json = "1"',
        ]
        if has_routes:
            deps.insert(0, 'axum = "0.7"')
            deps.insert(1, 'tokio = { version = "1", features = ["full"] }')
        if has_cors:
            deps.append('tower-http = { version = "0.5", features = ["cors"] }')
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
    def _dockerfile(crate_name: str, has_custom_ca: bool = False) -> str:
        """Build a multi-stage Dockerfile producing a slim native Rust container."""
        ca_steps = ""
        if has_custom_ca:
            ca_steps = (
                "COPY custom-ca.crt /usr/local/share/ca-certificates/custom-ca.crt\n"
                "RUN update-ca-certificates\n"
                'ENV SSL_CERT_FILE="/etc/ssl/certs/ca-certificates.crt"\n'
                'ENV CARGO_HTTP_CAINFO="/etc/ssl/certs/ca-certificates.crt"\n'
            )
        return (
            "FROM rust:1-slim-bookworm AS builder\n"
            "WORKDIR /app\n"
            f"{ca_steps}"
            "COPY Cargo.toml ./\n"
            "COPY src ./src\n"
            "RUN cargo build --release\n\n"
            "FROM debian:bookworm-slim AS runtime\n"
            "RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates "
            "&& rm -rf /var/lib/apt/lists/*\n"
            f"COPY --from=builder /app/target/release/{crate_name} /usr/local/bin/{crate_name}\n"
            "EXPOSE 8000\n"
            'ENV PORT="8000"\n'
            f'CMD ["/usr/local/bin/{crate_name}"]\n'
        )

    @staticmethod
    def _dockerignore() -> str:
        """Build .dockerignore excluding Cargo build artifacts."""
        return "target/\n**/*.rs.bk\n"
