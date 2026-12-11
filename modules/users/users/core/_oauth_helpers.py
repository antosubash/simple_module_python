"""Pure helper functions and constants shared by :mod:`users.core.oauth_settings`."""

from __future__ import annotations

import re
import uuid
from urllib.parse import urlsplit

# Microsoft's fixed "consumers" tenant (personal accounts): a GUID, but not one directory.
MICROSOFT_CONSUMERS_TENANT = uuid.UUID("9188040d-6c67-4c5b-b112-36a304b66dad")
DEFAULT_MICROSOFT_DISPLAY_NAME = "Microsoft"

_DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_MAX_DOMAIN_LEN = 253


def normalize_domain(domain: str) -> str:
    """Lowercase, IDNA-encoded bare hostname used for exact domain comparison."""
    value = domain.strip().lower()
    if not value:
        raise ValueError(f"not a domain: {domain!r}")
    try:
        ascii_domain = value.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValueError(f"not a domain: {domain!r}") from exc
    # Allow a single trailing FQDN root dot (including IDNA dot equivalents such
    # as U+3002/U+FF0E/U+FF61, which IDNA maps to ".") but never doubled dots.
    if ascii_domain.endswith("."):
        ascii_domain = ascii_domain[:-1]
    if not ascii_domain or len(ascii_domain) > _MAX_DOMAIN_LEN:
        raise ValueError(f"not a domain: {domain!r}")
    if not all(_DOMAIN_LABEL_RE.fullmatch(label) for label in ascii_domain.split(".")):
        raise ValueError(f"not a domain: {domain!r}")
    return ascii_domain


def is_tenant_guid(tenant: str) -> bool:
    """Whether a Microsoft ``tenant`` pins one work/school directory (a canonical GUID).

    ``common`` & co, non-canonical spellings and the personal-account ``consumers``
    tenant GUID do not qualify.
    """
    try:
        parsed = uuid.UUID(tenant)
    except ValueError:
        return False
    return str(parsed) == tenant.lower() and parsed != MICROSOFT_CONSUMERS_TENANT


def entra_issuer_tenant(issuer: str) -> str | None:
    """The tenant segment for an Entra issuer, or None for another provider."""
    parts = urlsplit(issuer)
    if parts.hostname in {
        "login.microsoftonline.com",
        "sts.windows.net",
        "login.microsoftonline.us",
        "login.chinacloudapi.cn",
        "login.partner.microsoftonline.cn",
    }:
        return parts.path.strip("/").split("/")[0]
    return None
