"""Select the web host's modules for app-free worker principal, directory and membership reads."""

from __future__ import annotations

import logging
import threading
from collections.abc import Collection
from typing import Any

from simple_module_core.access.principals import (
    PRINCIPALS_KEY,
    PrincipalRegistry,
    build_principal_registry,
)
from simple_module_core.access.tenancy import resolve_tenant_member_ids
from simple_module_core.access.user_directory import UserDirectory
from simple_module_core.modules.discovery import (
    discover_modules,
    select_auth_provider,
    topological_sort,
)

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_build_lock = threading.Lock()
_host_settings: Any = None
_app_registry: PrincipalRegistry | None = None
_cached_registry: tuple[int, PrincipalRegistry] | None = None
_revision = 0


def configure_principals(settings: Any) -> None:
    """The runner supplies its already merged host settings before tasks start."""
    global _host_settings, _app_registry, _cached_registry, _revision
    with _lock:
        _host_settings = settings
        _app_registry = None
        _cached_registry = None
        _revision += 1


def use_principal_registry(registry: PrincipalRegistry | None) -> None:
    """Eager tasks share the web app's providers and permission declarations."""
    global _app_registry, _cached_registry, _revision
    with _lock:
        _app_registry = registry
        _cached_registry = None
        _revision += 1


def principal_revision() -> int:
    """Invalidate cached factories when their principal configuration changes."""
    return _revision


def worker_principal_registry() -> PrincipalRegistry:
    """Build or return the cached :class:`PrincipalRegistry` without a FastAPI app."""
    global _cached_registry
    with _lock:
        if _app_registry is not None:
            return _app_registry
        if _cached_registry is not None and _cached_registry[0] == _revision:
            return _cached_registry[1]

    from simple_module_hosting import merge_host_settings

    with _build_lock:
        while True:
            with _lock:
                if _app_registry is not None:
                    return _app_registry
                revision = _revision
                host_settings = _host_settings
                if _cached_registry is not None and _cached_registry[0] == revision:
                    return _cached_registry[1]

            unavailable = False

            def _mark_unavailable(reason: str) -> None:
                nonlocal unavailable
                unavailable = True
                logger.warning(
                    "Host settings unavailable for worker principals; skipping cache: %s",
                    reason,
                )

            settings = (
                host_settings
                if host_settings is not None
                else merge_host_settings(
                    provision_secret_key=False,
                    warn_unavailable=_mark_unavailable,
                )
            )
            strict = not settings.is_development
            modules = discover_modules(enabled=settings.modules_enabled, strict=strict)
            modules = select_auth_provider(modules, settings.auth_provider, strict=strict)
            modules = topological_sort(modules, strict=strict)
            registry = build_principal_registry(modules, settings)
            with _lock:
                if _app_registry is not None:
                    return _app_registry
                if _revision != revision:
                    continue
                if not unavailable:
                    _cached_registry = (revision, registry)
                return registry


def _registry_for(db: Any = None) -> PrincipalRegistry:
    info = getattr(db, "info", None)
    bound = info.get(PRINCIPALS_KEY) if isinstance(info, dict) else None
    return bound if isinstance(bound, PrincipalRegistry) else worker_principal_registry()


def worker_user_directory(db: Any = None) -> UserDirectory:
    """The active auth provider's :class:`UserDirectory` without building the FastAPI app.

    Resolves the configured auth provider from the session's bound
    :class:`PrincipalRegistry` (when *db* is supplied) or the worker's cached
    registry (hydrated host settings, or the web app's registry in eager mode),
    with no FastAPI app, lifespan, or secret-key provisioning (#1396).
    """
    return _registry_for(db).directory


async def worker_tenant_member_ids(
    db: Any,
    tenant_id: str,
    user_ids: Collection[str] | None = None,
) -> set[str] | None:
    """Return members of *tenant_id* from *user_ids*, or ``None`` if no reader is registered.

    Worker counterpart to :func:`simple_module_core.access.tenancy.tenant_member_ids`:
    reads memberships through the session's bound :class:`PrincipalRegistry` (or
    the worker's cached registry for unbound sessions) without constructing a
    FastAPI app (#1396). ``user_ids=None`` requests all members of *tenant_id*.
    """
    return await resolve_tenant_member_ids(
        _registry_for(db).tenant_members, db, tenant_id, user_ids
    )
