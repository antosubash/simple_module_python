"""Lazy Inertia dependency that resolves from app state at request time."""

from __future__ import annotations

from ipaddress import ip_address
from typing import Annotated, Any

from fastapi import Depends, Request
from simple_module_core.modules.app_state import get_host_services
from simple_module_inertia import INERTIA_HEADER, Inertia, is_inertia_request

from simple_module_hosting.auth.token_guard import GATE_PAGE, mark_token_gate
from simple_module_hosting.frontend._inertia_shared import resolve_inertia_shared

SESSION_CLEAR_HISTORY_KEY = "_inertia_clear_history"


def _is_secure_browser_context(request: Request) -> bool:
    """True when browsers expose ``crypto.subtle`` for Inertia history encryption.

    Plain HTTP on non-loopback LAN addresses is not a secure context, so
    enabling ``encryptHistory`` there stalls Inertia's client history writes.
    """
    if request.url.scheme == "https":
        return True
    hostname = (request.url.hostname or "").lower().rstrip(".")
    if hostname == "localhost" or hostname.endswith(".localhost"):
        return True
    try:
        return ip_address(hostname).is_loopback
    except ValueError:
        return False


def _host_encrypt_history_enabled(request: Request) -> bool:
    scope = getattr(request, "scope", None)
    app = scope.get("app") if isinstance(scope, dict) else getattr(request, "app", None)
    if app is None or not hasattr(app, "state"):
        return True
    host_settings = getattr(get_host_services(app), "settings", None)
    return bool(getattr(host_settings, "inertia_encrypt_history", True))


def apply_inertia_history_policy(request: Request, inertia: Inertia) -> None:
    """Apply post-logout history clearing and encryption only when rendering a page."""
    original_render = inertia.render

    async def _render_with_history_policy(*args: Any, **kwargs: Any) -> Any:
        session = request.scope.get("session")
        should_clear = isinstance(session, dict) and bool(session.get(SESSION_CLEAR_HISTORY_KEY))
        if should_clear:
            inertia.clear_history()
        override = kwargs.get("encrypt_history")
        explicit_instance_choice = getattr(inertia, "_encrypt_history", None)
        if not _is_secure_browser_context(request):
            # Never emit encryptHistory in insecure browser contexts (no crypto.subtle),
            # even if InertiaConfig.encrypt_history or a route opted in.
            kwargs["encrypt_history"] = False
            if explicit_instance_choice is True:
                inertia.encrypt_history(False)
        elif (
            override is None
            and explicit_instance_choice is None
            and _host_encrypt_history_enabled(request)
            and getattr(request.state, "user", None) is not None
        ):
            inertia.encrypt_history()
        response = await original_render(*args, **kwargs)
        if should_clear and isinstance(session, dict):
            session.pop(SESSION_CLEAR_HISTORY_KEY, None)
        return response

    inertia.render = _render_with_history_policy  # type: ignore[method-assign]


async def get_inertia(request: Request) -> Inertia:
    """Resolve the Inertia instance from the app's configured dependency.

    This allows view endpoints to declare ``inertia: InertiaDep`` without
    needing the Inertia config at import time.
    """
    inertia_dep = request.app.state.inertia_dependency
    inertia = inertia_dep(request, None)

    shared = await resolve_inertia_shared(request)
    if shared:
        inertia.share(**shared)
    apply_inertia_history_policy(request, inertia)

    return inertia


# A route rendering a page refuses API tokens even behind a permission gate
# (``token_guard``): its props are a second, unscoped read API.
mark_token_gate(get_inertia, GATE_PAGE)

InertiaDep = Annotated[Inertia, Depends(get_inertia)]


# Re-exported so modules detect an Inertia visit the same way the adapter does and
# can await the layout props, without importing private hosting modules.
__all__ = [
    "INERTIA_HEADER",
    "SESSION_CLEAR_HISTORY_KEY",
    "InertiaDep",
    "apply_inertia_history_policy",
    "get_inertia",
    "is_inertia_request",
    "resolve_inertia_shared",
]
