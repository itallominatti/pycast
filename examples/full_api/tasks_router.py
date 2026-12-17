"""APIRouter demonstrating PATCH, Header, chained Depends, match, methods, and SharedState."""

from fastapi import APIRouter, Depends, Header
from models import ApiConfig, CounterState, TaskCreate, TaskResponse, TaskStatus

from pycast.runtime import Database, SharedState

router = APIRouter(prefix="/tasks")


def get_config() -> ApiConfig:
    """Load environment-backed configuration."""
    return ApiConfig()


def get_service_label(cfg: ApiConfig = Depends(get_config)) -> str:
    """Chained dependency formatting the service name."""
    return cfg.service_name.upper()


@router.post("", status_code=201)
async def create_task(
    payload: TaskCreate,
    state: SharedState[CounterState],
    x_caller: str = Header(..., alias="X-Caller"),
    service_label: str = Depends(get_service_label),
) -> TaskResponse:
    """Create a task, increment shared state, and normalize tags via list comprehension."""
    current: CounterState = await state.get()
    next_total: int = current.total + 1
    await state.set(CounterState(total=next_total))
    clean_tags: list[str] = [t.strip().upper() for t in payload.tags]
    return TaskResponse(
        code=payload.code,
        title=payload.title.strip(),
        status=TaskStatus.OPEN,
        normalized_tags=clean_tags,
        request_count=next_total,
        caller=x_caller,
        service=service_label,
    )


@router.patch("/{task_id}")
async def transition_task(task_id: int, action: str) -> str:
    """Use match/case to compute next task status label."""
    result: str = "unknown"
    match action:
        case "complete":
            result = f"task-{task_id}-done"
        case "reopen":
            result = f"task-{task_id}-open"
        case _:
            result = f"task-{task_id}-unchanged"
    return result


@router.get("/db-ping")
async def db_ping(db: Database) -> int:
    """Verify native SQLx SQLite connectivity."""
    val: int = await db.fetch_scalar_int("SELECT 42")
    return val
