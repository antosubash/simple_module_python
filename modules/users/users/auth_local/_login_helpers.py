"""Helpers for the local-auth login view (loopback check and safe redirects)."""

from __future__ import annotations

import json
import posixpath
from ipaddress import IPv6Address, ip_address
from urllib.parse import unquote, urlsplit

from fastapi import Request
from simple_module_core.web.redirect_safety import SESSION_NEXT_KEY, safe_next_or_none
from simple_module_hosting.auth.auth_policy import has_root_route, login_redirect_url
from simple_module_hosting.frontend._spa_mount import native_prefixes
from simple_module_inertia.protocol.response import location as inertia_location
from starlette.responses import RedirectResponse, Response

from users.core.constants import LOGIN_PAGE_PATH, PROFILE_PAGE_PATH


def is_direct_loopback(request: Request) -> bool:
    """True only for direct loopback requests with no forwarding headers."""
    if request.client is None or any(
        name in {"forwarded", "x-real-ip"} or name.startswith("x-forwarded-")
        for name in request.headers
    ):
        return False
    try:
        address = ip_address(request.client.host)
    except ValueError:
        return False
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_loopback


def safe_query_next(request: Request) -> str | None:
    """Return a safe same-origin ``?next=`` path within the size cap, else ``None``."""
    raw_next = request.query_params.get("next")
    if not raw_next or len(json.dumps(raw_next).encode()) > 1024:
        return None
    return safe_next_or_none(raw_next)


def _not_login_page(target: str | None) -> str | None:
    if target is None:
        return None
    normalized = posixpath.normpath(unquote(urlsplit(target).path)).rstrip("/") or "/"
    if normalized == LOGIN_PAGE_PATH:
        return None
    return target


def signed_in_login_destination(request: Request) -> str:
    """Resolve where an already signed-in visitor to ``/users/login`` should go.

    Precedence: safe ``?next=`` query param → saved session destination →
    ``host.login_redirect_url``. Self-redirects to ``/users/login`` (including
    dot-segments and percent-encoded paths) are rejected; when the host default
    resolves to bare ``/`` without a GET root route (or to ``/users/login``),
    falls back to ``/users/me``.
    """
    query_next = _not_login_page(safe_query_next(request))
    session_next = _not_login_page(safe_next_or_none(request.session.pop(SESSION_NEXT_KEY, None)))
    if query_next is not None:
        return query_next
    if session_next is not None:
        return session_next

    host_target = _not_login_page(login_redirect_url(request.app, "Users"))
    if host_target is None or (
        host_target == "/" and not has_root_route(request.app, request.scope)
    ):
        return PROFILE_PAGE_PATH
    return host_target


def _targets_native_page(request: Request, url: str) -> bool:
    path = urlsplit(url).path or "/"
    for prefix in native_prefixes(request.app):
        if prefix == "/":
            return True
        bare = prefix.rstrip("/")
        if path == bare or path.startswith(f"{bare}/"):
            return True
    return False


def redirect_for_request(request: Request, url: str) -> Response:
    """Return 409 ``X-Inertia-Location`` for Inertia visits to native pages, else 303."""
    if request.headers.get("x-inertia") == "true" and _targets_native_page(request, url):
        return inertia_location(url)
    return RedirectResponse(url, status_code=303)
