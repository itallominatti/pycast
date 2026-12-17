"""Extensible plugin system for mapping Python libraries to native Rust crates."""

from pycast.plugins.base import PluginContext, PyCastPlugin
from pycast.plugins.boto3_plugin import Boto3Plugin
from pycast.plugins.celery_plugin import CeleryPlugin
from pycast.plugins.django_ecosystem_plugin import DjangoEcosystemPlugin
from pycast.plugins.drf_plugin import DrfPlugin, DrfSubsetPlugin
from pycast.plugins.enterprise_plugins import (
    AppleIapPlugin,
    MediaAndOfficePlugin,
    SchedulerPlugin,
)
from pycast.plugins.pandas_plugin import PandasPlugin
from pycast.plugins.redis_plugin import RedisPlugin
from pycast.plugins.registry import PLUGIN_ENTRY_POINT_GROUP, PluginRegistry
from pycast.plugins.sqlalchemy_plugin import SqlAlchemyPlugin
from pycast.plugins.stdlib_plugin import StdlibPlugin

__all__ = [
    "AppleIapPlugin",
    "Boto3Plugin",
    "CeleryPlugin",
    "DjangoEcosystemPlugin",
    "DrfPlugin",
    "DrfSubsetPlugin",
    "MediaAndOfficePlugin",
    "PLUGIN_ENTRY_POINT_GROUP",
    "PandasPlugin",
    "PluginContext",
    "PluginRegistry",
    "PyCastPlugin",
    "RedisPlugin",
    "SchedulerPlugin",
    "SqlAlchemyPlugin",
    "StdlibPlugin",
]
