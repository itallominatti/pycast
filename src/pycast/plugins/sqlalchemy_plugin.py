"""Built-in SQLAlchemy / SQLModel declarative subset plugin mapped to SQLx."""


class SqlAlchemyPlugin:
    """Maps declarative SQLAlchemy / SQLModel queries to parameterized SQLx calls."""

    @property
    def name(self) -> str:
        """Return plugin name."""
        return "sqlalchemy"

    @property
    def handled_modules(self) -> frozenset[str]:
        """Unlock sqlalchemy and sqlmodel imports."""
        return frozenset({"sqlalchemy", "sqlmodel"})

    def cargo_dependencies(self) -> dict[str, str]:
        """SQLx dependency is managed by core Database feature."""
        return {}

    def rust_imports(self) -> tuple[str, ...]:
        """No extra Rust imports required."""
        return ()

    def rust_helpers(self) -> str:
        """No extra helpers required."""
        return ""

    def map_type(self, type_name: str) -> str | None:
        """Map Session to SQLx SqlitePool."""
        if type_name == "Session":
            return "sqlx::SqlitePool"
        return None

    def map_call(self, callee: str, args: list[str]) -> str | None:
        """Translate text(sql) to raw SQL string expression."""
        if callee in {"text", "sqlalchemy.text", "sqlmodel.text"} and len(args) == 1:
            return args[0]
        return None

    def map_method_call(
        self,
        receiver: str,
        receiver_type: str | None,
        method: str,
        args: list[str],
    ) -> str | None:
        """Translate session.execute(sql) to parameterized sqlx::query."""
        if receiver_type != "Session":
            return None
        if method == "execute" and len(args) == 1:
            return (
                f"sqlx::query(&{args[0]}).execute(&{receiver}).await"
                ".map(|r| r.rows_affected() as i64)"
                ".map_err(|e| AppError::new(StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))?"
            )
        return None
