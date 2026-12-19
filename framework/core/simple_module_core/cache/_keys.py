"""Unambiguous key encoding, length validation, lease naming, and failover validation."""

from __future__ import annotations

import hashlib
from typing import Literal

from simple_module_core.access.tenancy import (
    MissingTenantError,
    TenancyMode,
    is_valid_tenant_id,
)
from simple_module_core.cache._types import (
    CACHE_KEY_MAX_LENGTH,
    LEASE_NAME_MAX_LENGTH,
    VALID_CACHE_STORES,
    Scope,
)
from simple_module_core.runtime.context import sm_context


def encode_segment(value: str) -> str:
    """Escape ``%`` and ``:`` so tenant/app segments never collide across ``:`` boundaries."""
    return value.replace("%", "%25").replace(":", "%3A")


def app_scope_prefixes(prefix: str) -> tuple[str, ...]:
    """Return all key prefixes belonging to one application namespace."""
    if prefix:
        return (f"a:{encode_segment(prefix)}:",)
    return ("p:", "t:")


def scope_prefix_of(full_key: str) -> str:
    """Extract the app/tenant/platform prefix from a scoped key for bounded compaction."""
    if full_key.startswith("a:"):
        parts = full_key.split(":", 3)
        if len(parts) >= 3 and parts[2] == "p":
            return f"{parts[0]}:{parts[1]}:p:"
        if len(parts) >= 4 and parts[2] == "t":
            return f"{parts[0]}:{parts[1]}:t:{parts[3].split(':', 1)[0]}:"
        return f"{parts[0]}:{parts[1]}:"
    if full_key.startswith("p:"):
        return "p:"
    if full_key.startswith("t:"):
        parts = full_key.split(":", 2)
        if len(parts) >= 2:
            return f"t:{parts[1]}:"
        return "t:"
    return full_key.split(":", 1)[0] + ":" if ":" in full_key else full_key


def resolve_scope_prefix(
    *,
    prefix: str,
    scope: Scope,
    tenancy_mode: TenancyMode,
    default_tenant_id: str,
    tenant_id: str | None,
) -> str:
    """Compute ``[a:<enc_prefix>:]p:`` or ``[a:<enc_prefix>:]t:<enc_tid>:`` (fail-closed)."""
    base = f"a:{encode_segment(prefix)}:" if prefix else ""
    if scope == "platform":
        return f"{base}p:"
    if tenant_id is not None:
        tid = tenant_id
    elif tenancy_mode is TenancyMode.MULTI:
        if sm_context.all_tenants:
            raise MissingTenantError(
                "Tenant-scoped cache operation inside all_tenants() requires "
                "for_tenant(id) or platform()."
            )
        tid = sm_context.tenant_id
        if not tid or not is_valid_tenant_id(tid):
            raise MissingTenantError(
                "Tenant-scoped cache operation requires an active tenant context; "
                "use tenant_context(id), for_tenant(id), or platform()."
            )
    else:
        active = sm_context.tenant_id
        tid = active if (not sm_context.all_tenants and active) else default_tenant_id
    return f"{base}t:{encode_segment(tid)}:"


def build_full_key(scope_prefix: str, key: str) -> str:
    """Validate *key* and full scoped key length against ``CACHE_KEY_MAX_LENGTH`` (512)."""
    if not isinstance(key, str) or not key:
        raise ValueError("Cache key must be a non-empty string")
    full_key = f"{scope_prefix}{key}"
    if len(full_key) > CACHE_KEY_MAX_LENGTH:
        raise ValueError(
            f"Scoped cache key exceeds maximum length of {CACHE_KEY_MAX_LENGTH} "
            f"characters (got {len(full_key)})"
        )
    return full_key


def lease_name_for_cache(kind: Literal["lock", "swr"], full_key: str) -> str:
    """Derive a deterministic lease name bounded to ``LEASE_NAME_MAX_LENGTH`` (255)."""
    candidate = f"cache:{kind}:{full_key}"
    if len(candidate) <= LEASE_NAME_MAX_LENGTH:
        return candidate
    digest = hashlib.sha256(full_key.encode("utf-8")).hexdigest()
    return f"cache:{kind}:h:{digest}"


def validate_failover_stores(items: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """Validate and deduplicate-check failover store names."""
    allowed = VALID_CACHE_STORES - {"auto", "failover"}
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("cache_failover_stores entries must be non-empty strings")
        normalized = item.strip().lower()
        if normalized not in allowed:
            raise ValueError(
                f"Invalid cache failover store {item!r}; expected one of {sorted(allowed)}"
            )
        if normalized in seen:
            raise ValueError(f"Duplicate cache failover store {normalized!r}")
        seen.add(normalized)
        out.append(normalized)
    return tuple(out)


__all__ = [
    "app_scope_prefixes",
    "build_full_key",
    "encode_segment",
    "lease_name_for_cache",
    "resolve_scope_prefix",
    "scope_prefix_of",
    "validate_failover_stores",
]
