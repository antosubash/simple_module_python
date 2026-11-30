"""Host-owned cookie security and post-login destination for every provider."""

from __future__ import annotations

from fastapi import FastAPI
from simple_module_core.settings.environments import NON_PROD_ENVIRONMENTS
from starlette.routing import Match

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


def _has_root_route(app: FastAPI) -> bool:
    """Return True when the app registers a GET route or mount serving ``/``."""
    scope = {"type": "http", "method": "GET", "path": "/", "root_path": ""}
    for route in app.routes:
        match, _ = route.matches(scope)
        if match == Match.FULL:
            return True
    return False


def logout_redirect_url(app: FastAPI, *, fallback: str = _DEFAULT_LOGOUT_FALLBACK) -> str:
    """Resolve the post-logout destination.

    An explicit ``host.logout_redirect_url`` always wins. When left blank,
    redirects to ``/`` if the host serves a root route, otherwise ``fallback``
    (``/users/login``) so hosts without a landing page do not 404 after sign-out.
    """
    host = getattr(app.state, "host", None)
    settings = getattr(host, "settings", None)
    destination = getattr(settings, "logout_redirect_url", "") or ""
    if destination:
        return destination
    return "/" if _has_root_route(app) else fallback
