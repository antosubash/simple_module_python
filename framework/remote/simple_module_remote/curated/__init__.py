"""Curated command providers for ``simple_module_remote``."""

from __future__ import annotations

from simple_module_remote.curated.loader import (
    ENTRY_POINT_GROUP,
    apply_curated_providers,
    load_allowlist,
    load_providers,
)
from simple_module_remote.curated.provider import (
    CuratedContext,
    CuratedError,
    CuratedProvider,
    HiddenProvider,
)
from simple_module_remote.curated.settings import settings_provider
from simple_module_remote.curated.tenants import tenants_provider
from simple_module_remote.curated.users import users_provider

__all__ = [
    "ENTRY_POINT_GROUP",
    "CuratedContext",
    "CuratedError",
    "CuratedProvider",
    "HiddenProvider",
    "apply_curated_providers",
    "builtin_providers",
    "load_allowlist",
    "load_providers",
]


def builtin_providers() -> tuple[CuratedProvider, ...]:
    """The first-party curated command providers shipped with ``simple_module_remote``."""
    return (users_provider(), settings_provider(), tenants_provider())
