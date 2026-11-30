"""Restart-required markers and validator bodies for :class:`HostSettings`."""

from __future__ import annotations

import json
import re
from ipaddress import IPv4Address, ip_address
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from pydantic_core import PydanticCustomError
from simple_module_core.modules.discovery import DEFAULT_AUTH_PROVIDER
from simple_module_core.settings.stored_settings import RELATED_FIELDS_CTX
from simple_module_core.web.cors import WILDCARD as CORS_WILDCARD

if TYPE_CHECKING:
    from simple_module_hosting.config.host_settings import HostSettings

# Marks a field the running process cannot pick up without a restart, so the
# admin UI can say so rather than letting the edit look like it took effect.
_RESTART_DB = {"requires_restart": True, "group": "Database"}
_RESTART_GUARD = {"requires_restart": True, "group": "Request guards"}
DEFAULT_LOGIN_REDIRECT_URL = "/dashboard/"
_RESTART_API = {"requires_restart": True, "group": "API"}

# Consumed while create_app builds the tenant middleware, the strict tenant
# filter, the i18n registry and LocaleMiddleware, the auth provider and the
# public-route registry, the proxy middleware and logging — none of which the
# lifespan hydration can rebuild (#499). test_build_time_settings_marked keeps
# this in step with what create_app actually reads.
_RESTART_TENANCY = {"requires_restart": True, "group": "Tenancy"}
_RESTART_I18N = {"requires_restart": True, "group": "Localization"}
_RESTART_AUTH = {"requires_restart": True, "group": "Authentication"}
_RESTART_LOGGING = {"requires_restart": True, "group": "Logging"}
_RESTART_SECURITY = {"requires_restart": True, "group": "Security"}


def check_public_base_url(value: str) -> str:
    from urllib.parse import urlsplit

    value = value.strip().rstrip("/")
    parts = urlsplit(value)
    if value and not (parts.scheme in ("http", "https") and parts.netloc):
        raise ValueError("public_base_url must be an http(s) origin such as https://example.org")
    return value


def check_logout_redirect(value: str) -> str:
    from simple_module_core.web.redirect_safety import safe_next_or_none

    cleaned = value.strip()
    if not cleaned:
        return ""
    if safe_next_or_none(cleaned) is None:
        raise ValueError("logout_redirect_url must be a same-site absolute path")
    return cleaned


def check_rate(value: str) -> str:
    from simple_module_core.web.rate_limit import parse_rate

    parse_rate(value)  # raises RateLimitError (a ValueError) on a typo
    return value.strip()


def check_native_prefixes(value: list[str]) -> list[str]:
    cleaned = [prefix.strip() for prefix in value]
    for prefix in cleaned:
        if not prefix.startswith("/"):
            raise ValueError(f"native_link_prefixes entry {prefix!r} must start with '/'")
    return cleaned


_HOSTNAME_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


def _is_valid_frame_origin(token: str) -> bool:
    """Return True for host-bearing ``http(s)://`` origins (optional ``*.`` and port)."""
    if any(ch in token for ch in ("?", "#", "\\", "[", "]")):
        return False
    parsed = urlsplit(token)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not token.lower().startswith(f"{scheme}://"):
        return False
    if not parsed.netloc or parsed.netloc.endswith(":"):
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    if parsed.path or parsed.query or parsed.fragment:
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    if port is not None and not (1 <= port <= 65535):
        return False
    host = parsed.hostname
    if not host:
        return False
    try:
        # Chromium discards bracketed IPv6 CSP host sources; only IPv4 literals are portable.
        return isinstance(ip_address(host), IPv4Address)
    except ValueError:
        pass
    if host.startswith("*."):
        host = host[2:]
    if not host or len(host) > 253 or "*" in host:
        return False
    return all(_HOSTNAME_LABEL_RE.fullmatch(label) for label in host.split("."))


def normalize_csp_frame_src(value: Any) -> list[str]:
    """Parse JSON/comma-separated origins and validate each CSP ``frame-src`` token."""
    from simple_module_core.web.csp import is_valid_source

    items: Any
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return []
        if stripped.startswith("["):
            try:
                items = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"csp_frame_src invalid JSON array: {exc.msg}") from exc
        else:
            items = [part.strip() for part in stripped.split(",") if part.strip()]
    else:
        items = value

    if not isinstance(items, list):
        raise ValueError("csp_frame_src must be a list of origin strings")

    cleaned: list[str] = []
    for entry in items:
        if not isinstance(entry, str):
            raise ValueError(f"csp_frame_src entry {entry!r} must be a string")
        token = entry.strip()
        if not is_valid_source("frame-src", token) or not _is_valid_frame_origin(token):
            raise ValueError(
                f"csp_frame_src entry {entry!r} is not a valid CSP frame-src origin "
                "(expected http(s)://<host>[:port] with optional '*.' subdomain wildcard)"
            )
        if token not in cleaned:
            cleaned.append(token)
    return cleaned


def check_body_bytes(value: int) -> int:
    if value < 0:
        raise ValueError("max_request_body_bytes must be >= 0 (0 disables the guard)")
    return value


def normalize_auth_provider(value: str) -> str:
    return value.strip() or DEFAULT_AUTH_PROVIDER


def normalize_trusted_proxy(value: str | None) -> str | None:
    if value is None:
        return None
    return value.strip() or None


def check_default_tenant(value: str) -> str:
    from simple_module_db import PLATFORM_TENANT_ID, is_valid_tenant_id

    value = value.strip()
    if value == PLATFORM_TENANT_ID:
        raise ValueError(f"default_tenant {value!r} is reserved for platform-owned rows")
    if value and not is_valid_tenant_id(value):
        raise ValueError(f"default_tenant {value!r} is not a valid tenant id")
    return value


def check_cors_wildcard(settings: HostSettings) -> None:
    if settings.cors_allow_credentials and CORS_WILDCARD in settings.cors_allow_origins:
        raise PydanticCustomError(
            "cors_wildcard_credentials",
            "cors_allow_origins '*' cannot be combined with cors_allow_credentials",
            {RELATED_FIELDS_CTX: ["cors_allow_origins", "cors_allow_credentials"]},
        )


def check_default_locale_supported(settings: HostSettings) -> None:
    if settings.i18n_default_locale not in settings.i18n_supported_locales:
        # Model-level, so the error has no field location: the context
        # names both halves, letting lenient boot hydration drop whichever
        # one came from the DB instead of refusing to boot (#497).
        raise PydanticCustomError(
            "default_locale_unsupported",
            "i18n_default_locale '{default}' is not in i18n_supported_locales {supported}",
            {
                "default": settings.i18n_default_locale,
                "supported": settings.i18n_supported_locales,
                RELATED_FIELDS_CTX: ["i18n_default_locale", "i18n_supported_locales"],
            },
        )
