"""Typing primitives for PyCast native Rust runtime capabilities."""


class Database:
    """Typed SQL database handle compiled to sqlx::SqlitePool or sqlx::PgPool in Rust."""

    async def execute(self, query: str, params: list[str] | None = None) -> int:
        """Execute a parameterized SQL statement and return affected row count."""
        raise NotImplementedError("Database.execute runs natively in compiled Rust.")

    async def fetch_scalar_int(self, query: str, params: list[str] | None = None) -> int:
        """Execute a parameterized SQL query returning a single integer scalar."""
        raise NotImplementedError("Database.fetch_scalar_int runs natively in compiled Rust.")

    async def fetch_scalar_str(self, query: str, params: list[str] | None = None) -> str:
        """Execute a parameterized SQL query returning a single string scalar."""
        raise NotImplementedError("Database.fetch_scalar_str runs natively in compiled Rust.")

    async def fetch_one_as[T](
        self,
        model: type[T],
        query: str,
        params: list[str] | None = None,
    ) -> T:
        """Execute a parameterized SQL query and map a single row to a BaseModel."""
        raise NotImplementedError("Database.fetch_one_as runs natively in compiled Rust.")

    async def fetch_all_as[T](
        self,
        model: type[T],
        query: str,
        params: list[str] | None = None,
    ) -> list[T]:
        """Execute a parameterized SQL query and map all rows to a list of BaseModels."""
        raise NotImplementedError("Database.fetch_all_as runs natively in compiled Rust.")


class SharedState[T]:
    """Thread-safe shared mutable state compiled to Arc<RwLock<T>> in Rust."""

    async def get(self) -> T:
        """Read a cloned snapshot of the shared state."""
        raise NotImplementedError("SharedState.get runs natively in compiled Rust.")

    async def set(self, value: T) -> None:
        """Replace the shared state value under a write lock."""
        raise NotImplementedError("SharedState.set runs natively in compiled Rust.")


def verify_jwt(token: str, secret: str) -> str:
    """Verify an HS256 JWT token using Rust jsonwebtoken and return the subject claim."""
    raise NotImplementedError("verify_jwt runs natively in compiled Rust.")
