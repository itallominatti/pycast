"""Plugin registry coordinating built-in and entry_points-discovered PyCastPlugins."""

from importlib.metadata import entry_points

from pycast.plugins.base import PyCastPlugin
from pycast.plugins.boto3_plugin import Boto3Plugin
from pycast.plugins.celery_plugin import CeleryPlugin
from pycast.plugins.django_ecosystem_plugin import DjangoEcosystemPlugin
from pycast.plugins.drf_plugin import DrfPlugin
from pycast.plugins.enterprise_plugins import (
    AppleIapPlugin,
    MediaAndOfficePlugin,
    SchedulerPlugin,
)
from pycast.plugins.pandas_plugin import PandasPlugin
from pycast.plugins.redis_plugin import RedisPlugin
from pycast.plugins.sqlalchemy_plugin import SqlAlchemyPlugin
from pycast.plugins.stdlib_plugin import StdlibPlugin

PLUGIN_ENTRY_POINT_GROUP = "pycast.plugins"


class PluginRegistry:
    """Manages registered PyCastPlugins and routes imports, types, calls, and Cargo deps."""

    def __init__(self, plugins: list[PyCastPlugin] | None = None) -> None:
        """Initialize registry with explicit plugins or empty list."""
        self._plugins: list[PyCastPlugin] = list(plugins) if plugins is not None else []

    @classmethod
    def with_builtins(cls, discover_entry_points: bool = True) -> "PluginRegistry":
        """Create registry pre-loaded with official plugins and optional pip entry_points."""
        registry = cls(
            plugins=[
                StdlibPlugin(),
                RedisPlugin(),
                DrfPlugin(),
                DjangoEcosystemPlugin(),
                MediaAndOfficePlugin(),
                SchedulerPlugin(),
                AppleIapPlugin(),
                Boto3Plugin(),
                PandasPlugin(),
                SqlAlchemyPlugin(),
                CeleryPlugin(),
            ]
        )
        if discover_entry_points:
            registry.load_entry_points()
        return registry

    def load_entry_points(self, group: str = PLUGIN_ENTRY_POINT_GROUP) -> int:
        """Discover and register third-party plugins installed via pip entry_points."""
        loaded = 0
        for ep in entry_points(group=group):
            plugin_factory = ep.load()
            plugin = plugin_factory() if callable(plugin_factory) else plugin_factory
            self.register(plugin)
            loaded += 1
        return loaded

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
