"""Plugin registry coordinating library adapters across parsing and Rust codegen."""

from pycast.plugins.base import PyCastPlugin
from pycast.plugins.drf_plugin import DrfSubsetPlugin
from pycast.plugins.redis_plugin import RedisPlugin


class PluginRegistry:
    """Manages registered PyCastPlugins and routes imports, types, calls, and Cargo deps."""

    def __init__(self, plugins: list[PyCastPlugin] | None = None) -> None:
        """Initialize registry with explicit plugins or built-in defaults."""
        self._plugins: list[PyCastPlugin] = list(plugins) if plugins is not None else []

    @classmethod
    def with_builtins(cls) -> "PluginRegistry":
        """Create a registry pre-loaded with official PyCast built-in plugins."""
        return cls(plugins=[RedisPlugin(), DrfSubsetPlugin()])

    def register(self, plugin: PyCastPlugin) -> None:
        """Register an additional plugin adapter."""
        self._plugins.append(plugin)

    def allowed_modules(self) -> frozenset[str]:
        """Return all top-level Python module names allowed by registered plugins."""
        modules: set[str] = set()
        for plugin in self._plugins:
            modules.update(plugin.handled_modules)
        return frozenset(modules)

    def active_plugins(self, imported_modules: frozenset[str]) -> list[PyCastPlugin]:
        """Return plugins whose handled modules intersect with the module's imports."""
        return [
            plugin
            for plugin in self._plugins
            if plugin.handled_modules.intersection(imported_modules)
        ]

    def map_type(self, type_name: str) -> str | None:
        """Resolve a plugin-owned Python type name to its Rust type."""
        for plugin in self._plugins:
            mapped = plugin.map_type(type_name)
            if mapped is not None:
                return mapped
        return None

    def map_call(
        self,
        callee: str,
        args: list[str],
        active: list[PyCastPlugin],
    ) -> str | None:
        """Ask active plugins to translate a call expression to Rust."""
        for plugin in active:
            mapped = plugin.map_call(callee, args)
            if mapped is not None:
                return mapped
        return None

    def map_method_call(
        self,
        receiver: str,
        receiver_type: str | None,
        method: str,
        args: list[str],
        active: list[PyCastPlugin],
    ) -> str | None:
        """Ask active plugins to translate a method call expression to Rust."""
        for plugin in active:
            mapped = plugin.map_method_call(receiver, receiver_type, method, args)
            if mapped is not None:
                return mapped
        return None
