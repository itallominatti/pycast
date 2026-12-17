"""Built-in Django REST Framework (DRF) subset plugin foundation."""


class DrfSubsetPlugin:
    """Unlocks DRF Serializer and Response primitives for incremental DRF compilation."""

    @property
    def name(self) -> str:
        """Return plugin name."""
        return "drf_subset"

    @property
    def handled_modules(self) -> frozenset[str]:
        """Unlock rest_framework imports for strict DRF subset modules."""
        return frozenset({"rest_framework"})

    def cargo_dependencies(self) -> dict[str, str]:
        """DRF subset reuses Axum and Serde without extra crates."""
        return {}

    def rust_imports(self) -> tuple[str, ...]:
        """No extra Rust imports required beyond Axum/Serde."""
        return ()

    def rust_helpers(self) -> str:
        """No extra Rust helpers required for DRF subset."""
        return ""

    def map_type(self, type_name: str) -> str | None:
        """DRF Serializers map through standard ModelIR structs."""
        return None

    def map_call(self, callee: str, args: list[str]) -> str | None:
        """Translate DRF Response(data) into the inner payload expression."""
        if callee == "Response" and len(args) == 1:
            return args[0]
        return None

    def map_method_call(
        self,
        receiver: str,
        receiver_type: str | None,
        method: str,
        args: list[str],
    ) -> str | None:
        """No DRF-specific method overrides required in subset v1."""
        return None
