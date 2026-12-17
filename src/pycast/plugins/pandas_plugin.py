"""Built-in Pandas plugin mapping DataFrame operations to native Rust Polars."""


class PandasPlugin:
    """Translates typed pandas DataFrame operations to the native Rust polars crate."""

    @property
    def name(self) -> str:
        """Return plugin name."""
        return "pandas"

    @property
    def handled_modules(self) -> frozenset[str]:
        """Unlock pandas imports."""
        return frozenset({"pandas"})

    def cargo_dependencies(self) -> dict[str, str]:
        """Require native Rust polars crate."""
        return {"polars": '{ version = "0.43", features = ["lazy", "csv"] }'}

    def rust_imports(self) -> tuple[str, ...]:
        """Import Polars prelude."""
        return ("use polars::prelude::*;",)

    def rust_helpers(self) -> str:
        """Emit Polars CSV loader helper."""
        err = ".map_err(|e| AppError::new(StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))"
        return (
            "pub fn pycast_read_csv(path: String) -> Result<DataFrame, AppError> {\n"
            "    CsvReadOptions::default()\n"
            "        .try_into_reader_with_file_path(Some(path.into()))\n"
            f"        {err}?\n"
            "        .finish()\n"
            f"        {err}\n"
            "}"
        )

    def map_type(self, type_name: str) -> str | None:
        """Map pandas DataFrame to Polars DataFrame."""
        if type_name == "DataFrame":
            return "polars::prelude::DataFrame"
        return None

    def map_call(self, callee: str, args: list[str]) -> str | None:
        """Translate pandas.read_csv(path) to pycast_read_csv(path)?."""
        if callee in {"pandas.read_csv", "pd.read_csv"} and len(args) == 1:
            return f"pycast_read_csv({args[0]})?"
        return None

    def map_method_call(
        self,
        receiver: str,
        receiver_type: str | None,
        method: str,
        args: list[str],
    ) -> str | None:
        """Translate DataFrame.head(n) and DataFrame.select(cols) to Polars."""
        if receiver_type != "DataFrame":
            return None
        if method == "head" and len(args) == 1:
            return f"{receiver}.head(Some(({args[0]}) as usize))"
        if method == "height" and not args:
            return f"({receiver}.height() as i64)"
        if method == "select" and len(args) == 1:
            return (
                f"{receiver}.select({args[0]})"
                ".map_err(|e| AppError::new(StatusCode::BAD_REQUEST, e.to_string()))?"
            )
        return None
