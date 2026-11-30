"""Helpers for the local-auth login view (loopback check and safe redirects)."""

from __future__ import annotations

import json
from ipaddress import IPv6Address, ip_address
from urllib.parse import urlsplit

from fastapi import Request
from simple_module_core.web.redirect_safety import SESSION_NEXT_KEY, safe_next_or_none
from simple_module_hosting.auth.auth_policy import login_redirect_url

_LOGIN_PATH = "/users/login"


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
    if urlsplit(target).path.rstrip("/") == _LOGIN_PATH:
        return None
    return target


def signed_in_login_destination(request: Request) -> str:
    """Resolve where an already signed-in visitor to ``/users/login`` should go."""
    query_next = _not_login_page(safe_query_next(request))
    session_next = _not_login_page(safe_next_or_none(request.session.pop(SESSION_NEXT_KEY, None)))
    return query_next or session_next or login_redirect_url(request.app, "Users")
