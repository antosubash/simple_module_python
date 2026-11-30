"""Host-owned cookie security and post-login destination for every provider."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI
from simple_module_core.settings.environments import NON_PROD_ENVIRONMENTS
from starlette.routing import Host, Match, Mount
from starlette.staticfiles import StaticFiles

from simple_module_hosting.config._host_settings_support import DEFAULT_LOGIN_REDIRECT_URL
from simple_module_hosting.config.settings import Settings

_DASHBOARD_MODULE = "Dashboard"
_DEFAULT_LOGOUT_FALLBACK = "/users/login"


def session_cookie_is_secure(settings: Settings) -> bool:
    """An explicit host choice wins; otherwise non-production permits HTTP."""
    if settings.session_cookie_secure is not None:
        return settings.session_cookie_secure
    return settings.environment not in NON_PROD_ENVIRONMENTS


def login_redirect_url(app: FastAPI, provider: str) -> str:
    """Resolve the live host destination, falling back to ``/`` when Dashboard is absent."""
    del provider
    destination = app.state.host.settings.login_redirect_url
    if destination != DEFAULT_LOGIN_REDIRECT_URL:
        return destination
    if any(m.meta.name == _DASHBOARD_MODULE for m in app.state.sm.modules):
        return destination
    return "/"


def _get_probe(scope: Mapping[str, Any] | None, path: str = "/") -> dict[str, Any]:
    """Build an isolated ``GET <path>`` ASGI scope without FastAPI's per-request state."""
    probe: dict[str, Any] = (
        {k: v for k, v in scope.items() if k != "fastapi"} if scope is not None else {}
    )
    probe["type"] = "http"
    probe["method"] = "GET"
    probe["path"] = path
    probe.setdefault("root_path", "")
    probe.setdefault("headers", [])
    return probe


def _router_route_kind(router: Any, scope: Mapping[str, Any] | None, path: str = "/") -> str | None:
    """Return ``'route'``, ``'frontend'``, or ``None`` for ``GET <path>``."""
    partial = False
    for route in router.routes:
        probe = _get_probe(scope, path)
        match, child_scope = route.matches(probe)
        if match == Match.FULL:
            if isinstance(route, (Host, Mount)):
                if isinstance(route, Mount) and isinstance(route.app, StaticFiles):
                    return "route" if getattr(route.app, "html", False) else None
                child_router = getattr(route.app, "router", route.app)
                if hasattr(child_router, "routes"):
                    return _router_route_kind(child_router, {**probe, **child_scope}, path)
            return "route"
        if match == Match.PARTIAL:
            partial = True
    if partial:
        return None
    low_priority = getattr(router, "_match_low_priority", None)
    if low_priority is not None and low_priority(_get_probe(scope, path))[0] == Match.FULL:
        return "frontend"
    return None


def has_root_route(app: FastAPI, scope: Mapping[str, Any] | None = None) -> bool:
    """Return True when the app registers a GET route, mount, or frontend serving ``/``."""
    return _router_route_kind(app.router, scope, "/") is not None


def is_frontend_route(app: FastAPI, path: str, scope: Mapping[str, Any] | None = None) -> bool:
    """Return True when ``GET <path>`` resolves to a FastAPI low-priority frontend route."""
    return _router_route_kind(app.router, scope, path) == "frontend"


def logout_redirect_url(
    app: FastAPI,
    *,
    fallback: str = _DEFAULT_LOGOUT_FALLBACK,
    scope: Mapping[str, Any] | None = None,
) -> str:
    """Resolve the post-logout destination for local Users sign-out.

    An explicit ``host.logout_redirect_url`` always wins. When left blank,
    redirects to ``/`` if the host serves a root route, otherwise ``fallback``
    (``/users/login``) so hosts without a landing page do not 404 after sign-out.
    """
    host = getattr(app.state, "host", None)
    settings = getattr(host, "settings", None)
    destination = getattr(settings, "logout_redirect_url", "") or ""
    if destination:
        return destination
    return "/" if has_root_route(app, scope) else fallback
