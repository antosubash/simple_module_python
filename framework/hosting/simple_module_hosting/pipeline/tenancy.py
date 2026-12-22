"""The host's tenancy, for modules, without reading the middleware stack (#418).

Use ``require_tenant()`` as a router dependency on any surface that reads or
writes ``MultiTenantMixin`` tables. List it **before** ``get_db``: yield
dependencies exit in reverse order, and the session's commit has to run while
the tenant is still bound.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

from fastapi import HTTPException, Request
from simple_module_core.access.tenancy import TenancyMode
from simple_module_core.access.tenant_required import TENANT_REQUIRED_DETAIL, TenantRequired
from simple_module_core.modules.app_state import get_services
from simple_module_db import DEFAULT_TENANT_ID, is_valid_tenant_id, tenant_context

__all__ = [
    "TenancyMode",
    "require_tenant",
    "single_tenant_id",
    "tenancy_mode",
    "tenant_vary",
]


def mode_for(settings: Any) -> TenancyMode:
    """The mode ``create_app`` builds for ``settings`` — the one place it is decided.

    Internal to ``create_app``; not part of the public contract. Modules read
    the mode from the app with :func:`tenancy_mode`.
    """
    return TenancyMode.MULTI if getattr(settings, "multi_tenant", False) else TenancyMode.SINGLE


def tenancy_mode(app: Any) -> TenancyMode:
    """Whether ``app`` scopes requests to tenants.

    ``SINGLE`` for an app built outside ``create_app``.
    """
    sm = get_services(app)
    return getattr(sm, "tenancy", TenancyMode.SINGLE)


def single_tenant_id(app: Any) -> str:
    """The tenant every request of a single-tenant host runs in.

    ``default_tenant`` when set, else ``DEFAULT_TENANT_ID`` (``"default"``).
    """
    sm = get_services(app)
    db = getattr(sm, "db", None)
    return getattr(db, "default_tenant_id", None) or DEFAULT_TENANT_ID


def tenant_vary(request: Request) -> tuple[str, ...]:
    """Request headers the resolved tenant depended on.

    For routes that set their own cache headers; ``()`` when none were recorded.
    """
    return tuple(getattr(request.state, "tenant_vary", ()) or ())


def require_tenant(
    *,
    on_missing: int | Callable[[Request], Exception] | None = None,
    detail: str | None = None,
) -> Callable[[Request], AsyncIterator[str]]:
    """FastAPI yield-dependency that binds the request's tenant for the rest of the request.

    On a single-tenant host it binds :func:`single_tenant_id`, so the route
    works with or without ``TenantMiddleware``. On a multi-tenant host it binds
    what the middleware resolved, and with nothing resolved raises
    ``HTTPException(on_missing, detail)`` — or ``on_missing(request)`` when that
    is a callable, for a surface that should answer, say, 404 instead.

    With neither argument given the 403 is a ``TenantRequired``, which the
    ``tenants`` module answers with a redirect to its organisation picker on a
    signed-in user's page request (``/api`` and mutations keep the 403, as does
    a host without ``tenants``). Passing ``on_missing`` or ``detail`` opts out.

    It is an *async* generator on purpose: a sync generator dependency runs in
    a threadpool, and the contextvar it set would never reach the endpoint.
    """

    async def dependency(request: Request) -> AsyncIterator[str]:
        if tenancy_mode(request.app) is TenancyMode.SINGLE:
            tenant = single_tenant_id(request.app)
        else:
            tenant = getattr(request.state, "tenant_id", None)
            if tenant is None or not is_valid_tenant_id(tenant):
                if on_missing is None and detail is None:
                    raise TenantRequired
                if on_missing is None or isinstance(on_missing, int):
                    raise HTTPException(
                        status_code=403 if on_missing is None else on_missing,
                        detail=TENANT_REQUIRED_DETAIL if detail is None else detail,
                    )
                raise on_missing(request)
        with tenant_context(tenant):
            yield tenant

    return dependency
