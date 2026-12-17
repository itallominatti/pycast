"""Reproducible benchmark runner comparing FastAPI+Uvicorn, DRF+Gunicorn, and PyCast+Axum."""

import argparse
import concurrent.futures
import json
import subprocess
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from pycast.application.compiler import PyCastCompiler


@dataclass(frozen=True)
class BenchmarkMetrics:
    """Measured runtime and container metrics for one target stack."""

    name: str
    image_size: str
    memory_usage: str
    req_per_sec: float
    p50_ms: float
    p99_ms: float


def _run_cmd(cmd: list[str]) -> str:
    """Execute a subprocess command and return stripped stdout."""
    proc = subprocess.run(cmd, check=True, capture_output=True, text=True)
    return proc.stdout.strip()


def _percentile(sorted_values: list[float], pct: float) -> float:
    """Return percentile in milliseconds from sorted latency samples."""
    if not sorted_values:
        return 0.0
    index = min(len(sorted_values) - 1, int(len(sorted_values) * pct))
    return sorted_values[index]


def _benchmark_endpoint(
    url: str,
    total_requests: int,
    concurrency: int,
) -> tuple[float, float, float]:
    """Execute concurrent POST requests and return (req/s, p50_ms, p99_ms)."""
    payload = json.dumps({"n": 1000, "label": "pycast"}).encode("utf-8")

    def single_request() -> float:
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.perf_counter()
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
        return (time.perf_counter() - t0) * 1000.0

    start = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        latencies = list(pool.map(lambda _: single_request(), range(total_requests)))
    elapsed = time.perf_counter() - start
    latencies.sort()
    return total_requests / elapsed, _percentile(latencies, 0.50), _percentile(latencies, 0.99)


def _measure_target(
    name: str,
    image_tag: str,
    build_dir: Path,
    port: int,
    total_requests: int,
    concurrency: int,
) -> BenchmarkMetrics:
    """Build image, launch container, measure RAM and HTTP performance, and clean up."""
    _run_cmd(["docker", "build", "-t", image_tag, str(build_dir)])
    image_size = _run_cmd(["docker", "images", image_tag, "--format", "{{.Size}}"])
    cid = _run_cmd(["docker", "run", "-d", "--rm", "-p", f"{port}:8000", image_tag])
    try:
        time.sleep(2.5)
        url = f"http://127.0.0.1:{port}/compute"
        _benchmark_endpoint(url, total_requests=20, concurrency=4)
        rps, p50, p99 = _benchmark_endpoint(
            url,
            total_requests=total_requests,
            concurrency=concurrency,
        )
        mem = _run_cmd(["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", cid])
        return BenchmarkMetrics(
            name=name,
            image_size=image_size,
            memory_usage=mem.split("/")[0].strip(),
            req_per_sec=rps,
            p50_ms=p50,
            p99_ms=p99,
        )
    finally:
        subprocess.run(["docker", "rm", "-f", cid], check=False, capture_output=True)


def _prepare_python_context(
    source_dir: Path,
    target_dir: Path,
    ca_cert: Path | None,
) -> Path:
    """Copy Python benchmark directory and inject corporate CA cert if provided."""
    target_dir.mkdir(parents=True, exist_ok=True)
    app_src = (source_dir / "app.py").read_text(encoding="utf-8")
    (target_dir / "app.py").write_text(app_src, encoding="utf-8")
    dockerfile = (source_dir / "Dockerfile").read_text(encoding="utf-8")
    if ca_cert is not None:
        (target_dir / "custom-ca.crt").write_text(
            ca_cert.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        ca_block = (
            "COPY custom-ca.crt /usr/local/share/ca-certificates/custom-ca.crt\n"
            "RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates "
            "&& update-ca-certificates && rm -rf /var/lib/apt/lists/*\n"
            'ENV SSL_CERT_FILE="/etc/ssl/certs/ca-certificates.crt"\n'
            'ENV PIP_CERT="/etc/ssl/certs/ca-certificates.crt"\n'
        )
        dockerfile = dockerfile.replace("WORKDIR /app\n", f"WORKDIR /app\n{ca_block}", 1)
    (target_dir / "Dockerfile").write_text(dockerfile, encoding="utf-8")
    return target_dir


def main() -> None:
    """Compile PyCast benchmark target and print Markdown comparison table."""
    parser = argparse.ArgumentParser(description="Benchmark FastAPI vs DRF vs PyCast.")
    parser.add_argument("--requests", type=int, default=400, help="Total requests per stack.")
    parser.add_argument("--concurrency", type=int, default=16, help="Concurrent worker threads.")
    parser.add_argument("--ca-cert", type=Path, default=None, help="Optional CA cert for Docker.")
    args = parser.parse_args()

    bench_root = Path(__file__).resolve().parent
    dist_root = bench_root.parent / "dist"
    pycast_out = dist_root / "bench_pycast"
    PyCastCompiler().build_file(
        source_path=bench_root / "fastapi_app" / "app.py",
        output_dir=pycast_out,
        app_name="bench_pycast",
        ca_cert_path=args.ca_cert,
        distroless=True,
    )
    fastapi_dir = _prepare_python_context(
        bench_root / "fastapi_app", dist_root / "bench_fastapi", args.ca_cert
    )
    drf_dir = _prepare_python_context(
        bench_root / "drf_app", dist_root / "bench_drf", args.ca_cert
    )

    targets = [
        ("PyCast + Axum (distroless)", "pycast-bench-rust", pycast_out, 18101),
        ("FastAPI + Uvicorn", "pycast-bench-fastapi", fastapi_dir, 18102),
        ("Django DRF + Gunicorn", "pycast-bench-drf", drf_dir, 18103),
    ]

    results = [
        _measure_target(name, tag, path, port, args.requests, args.concurrency)
        for name, tag, path, port in targets
    ]

    print("| Stack | Image Size | RAM | Req/s | p50 (ms) | p99 (ms) |")
    print("| :--- | ---: | ---: | ---: | ---: | ---: |")
    for m in results:
        print(
            f"| {m.name} | {m.image_size} | {m.memory_usage} | "
            f"{m.req_per_sec:.1f} | {m.p50_ms:.2f} | {m.p99_ms:.2f} |"
        )


if __name__ == "__main__":
    main()
