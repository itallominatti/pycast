"""Typing primitives for PyCast native Rust runtime capabilities."""


class Database:
    """Typed SQL database handle compiled to sqlx::SqlitePool in Rust."""

    async def execute(self, query: str) -> int:
        """Execute a SQL statement and return affected row count."""
        raise NotImplementedError("Database.execute runs natively in compiled Rust.")

    async def fetch_scalar_int(self, query: str) -> int:
        """Execute a SQL query returning a single integer scalar."""
        raise NotImplementedError("Database.fetch_scalar_int runs natively in compiled Rust.")

    async def fetch_scalar_str(self, query: str) -> str:
        """Execute a SQL query returning a single string scalar."""
        raise NotImplementedError("Database.fetch_scalar_str runs natively in compiled Rust.")


class SharedState[T]:
    """Thread-safe shared mutable state compiled to Arc<RwLock<T>> in Rust."""

    async def get(self) -> T:
        """Read a cloned snapshot of the shared state."""
        raise NotImplementedError("SharedState.get runs natively in compiled Rust.")

    async def set(self, value: T) -> None:
        """Replace the shared state value under a write lock."""
        raise NotImplementedError("SharedState.set runs natively in compiled Rust.")
