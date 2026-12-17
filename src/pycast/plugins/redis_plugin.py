"""Built-in Redis plugin mapping Python redis client calls to Rust 'redis' crate."""


class RedisPlugin:
    """Translates typed Redis client operations to the native Rust 'redis' crate."""

    @property
    def name(self) -> str:
        """Return plugin name."""
        return "redis"

    @property
    def handled_modules(self) -> frozenset[str]:
        """Unlock 'redis' imports."""
        return frozenset({"redis"})

    def cargo_dependencies(self) -> dict[str, str]:
        """Require the native Rust redis crate."""
        return {"redis": '"0.27"'}

    def rust_imports(self) -> tuple[str, ...]:
        """Import redis::Commands trait."""
        return ("use redis::Commands;",)

    def rust_helpers(self) -> str:
        """Emit thin Rust helper wrapper around redis::Client."""
        return (
            "pub fn pycast_redis_connect(url: String) -> Result<redis::Connection, AppError> {\n"
            "    let client = redis::Client::open(url)\n"
            "        .map_err(|e| AppError::new(StatusCode::BAD_GATEWAY, e.to_string()))?;\n"
            "    client\n"
            "        .get_connection()\n"
            "        .map_err(|e| AppError::new(StatusCode::BAD_GATEWAY, e.to_string()))\n"
            "}"
        )

    def map_type(self, type_name: str) -> str | None:
        """Map Redis connection type name."""
        if type_name == "Redis":
            return "redis::Connection"
        return None

    def map_call(self, callee: str, args: list[str]) -> str | None:
        """Translate redis.from_url(url) to pycast_redis_connect(url)?."""
        if callee == "redis.from_url" and len(args) == 1:
            return f"pycast_redis_connect({args[0]})?"
        return None

    def map_method_call(
        self,
        receiver: str,
        receiver_type: str | None,
        method: str,
        args: list[str],
    ) -> str | None:
        """Translate .get(k), .set(k, v), and .delete(k) on Redis connections."""
        if receiver_type != "Redis":
            return None
        err = ".map_err(|e| AppError::new(StatusCode::BAD_GATEWAY, e.to_string()))?"
        if method == "get" and len(args) == 1:
            return f"{receiver}.get::<_, Option<String>>({args[0]}){err}"
        if method == "set" and len(args) == 2:
            return f"{receiver}.set::<_, _, ()>({args[0]}, {args[1]}){err}"
        if method == "delete" and len(args) == 1:
            return f"{receiver}.del::<_, i64>({args[0]}){err}"
        return None
