# PyCast

**PyCast** compiles strictly typed Python (**FastAPI + Pydantic**, **Django REST Framework**, and **`@dataclass`/OOP domain modules**) into **native Rust** (**Axum + Tokio + Serde + SQLx**) packaged as zero-Python Docker images (`--distroless` ~25 MB) or native **PyO3 + Maturin** Python extensions (`--pyo3`).

## Key Capabilities

- **Strict Static Type & Expression Checker (`pycast check`)**: Rejects untyped parameters, returns, and local variables, `Any`, dynamic builtins (`eval`, `exec`, `getattr`), and expression type mismatches (`1 + "a"`) before `rustc` ever runs.
- **FastAPI + Pydantic → Axum 0.7 + Tokio + Serde**:
  - Multi-file projects (`src/<mod>.rs` submodules), `APIRouter`, `Depends` chains, `Header`, `Cookie`, `UploadFile` (`Multipart`), `BackgroundTasks` (`tokio::spawn`), strict `CORSMiddleware`, `BaseSettings`, `Field` constraints + regex `pattern`, `EmailStr`, `Literal`, `Enum`, `UUID`, `datetime`, `Decimal`, `Union`, and `@field_validator`.
- **Django & DRF Plugin**:
  - `models.Model` + QuerySets (`all`, `filter`, `get`, `count`, `Q`, `F`, `annotate`, `Subquery`, `OuterRef`, `order_by`, `select_related`, `prefetch_related`) + automatic `migrations/0001_initial.sql`.
  - `Serializer`/`ModelSerializer`, `SerializerMethodField`, `@api_view`, `APIView`, `ViewSet`, `ModelViewSet`, `DefaultRouter`, `@action`, `IsAuthenticated`, custom `BasePermission`, `UserRateThrottle` (`429`), `PageNumberPagination`, `SearchFilter`/`OrderingFilter`, and `request.user`/`query_params`/`META`.
- **Extensible Plugin Architecture (`pycast.plugins` entry_points)**:
  - Built-in plugins: `redis`, `boto3` (`aws-sdk-s3`/`sqs`), `pandas` (`polars`), `sqlalchemy`/`sqlmodel` (`sqlx`), `celery` (`lapin`), `django_ses` (`aws-sdk-sesv2`), `nh3` (`ammonia`), `PIL` (`image`), `openpyxl` (`calamine`/`rust_xlsxwriter`), `apscheduler` (`tokio-cron-scheduler`), `appstoreserverlibrary` (X.509 ES256 JWS).
- **Production DevSecOps**:
  - `--distroless` (`gcr.io/distroless/cc-debian12:nonroot`, no shell), `--auditable` (`cargo-auditable` ELF metadata for Trivy/Grype), `--lockfile Cargo.lock` (`--locked`), `--db-backend sqlite|postgres`, `--ca-cert`, and `--pyo3`.

## Quickstart

```bash
pip install -e ".[dev]"

pycast check examples/users_api/app.py
pycast build examples/users_api/app.py -o dist/users_api --name users_api --distroless --auditable
```

Compile, build, and run in one command:

```bash
pycast run examples/users_api/app.py --distroless -p 8000
```

Compile a pure Python domain module into a native PyO3 Rust extension:

```bash
pycast build domain_math.py -o dist/elite_core --name elite_core --pyo3
```

## Reproducible Benchmark (FastAPI vs DRF vs PyCast)

```bash
python benchmarks/run_benchmark.py --requests 400 --concurrency 16
```

## Development

```bash
ruff check src tests examples benchmarks
mypy src tests
pytest
```
