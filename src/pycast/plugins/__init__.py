"""Extensible plugin system for mapping Python libraries to native Rust crates."""

from pycast.plugins.base import PluginContext, PyCastPlugin
from pycast.plugins.drf_plugin import DrfPlugin, DrfSubsetPlugin
from pycast.plugins.redis_plugin import RedisPlugin
from pycast.plugins.registry import PluginRegistry

__all__ = [
    "DrfPlugin",
    "DrfSubsetPlugin",
    "PluginContext",
    "PluginRegistry",
    "PyCastPlugin",
    "RedisPlugin",
]
