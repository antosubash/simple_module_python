"""Host-owned cookie security and post-login destination for every provider."""

from __future__ import annotations

from fastapi import FastAPI
from simple_module_core.settings.environments import NON_PROD_ENVIRONMENTS

from simple_module_hosting.config._host_settings_support import DEFAULT_LOGIN_REDIRECT_URL
from simple_module_hosting.config.settings import Settings

_DASHBOARD_MODULE = "Dashboard"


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
