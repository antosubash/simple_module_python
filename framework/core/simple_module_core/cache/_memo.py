"""Request-scoped memoization and tenant prefix helpers for :class:`CacheRepository`."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from simple_module_core.access.tenancy import (
    MissingTenantError,
    TenancyMode,
    is_valid_tenant_id,
)
from simple_module_core.cache._codec import decode_value, encode_value
from simple_module_core.cache._types import CacheStore, Duration, Scope, StoredEntry, coerce_seconds
from simple_module_core.eventing.invalidation import Invalidation, InvalidationBus
from simple_module_core.runtime.context import sm_context
from simple_module_core.runtime.datetimes import utcnow
from simple_module_core.runtime.memo import get_memo_namespace


@dataclass(slots=True)
class MemoSlot:
    entry: StoredEntry | None
    decoded: dict[Any, Any] = field(default_factory=dict)


def resolve_scope_prefix(
    *,
    prefix: str,
    scope: Scope,
    tenancy_mode: TenancyMode,
    default_tenant_id: str,
    tenant_id: str | None,
) -> str:
    """Compute ``<prefix>:p:`` or ``<prefix>:t:<tid>:``, failing closed in MULTI mode."""
    base = f"{prefix}:" if prefix else ""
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
        if not is_valid_tenant_id(tid):
            raise MissingTenantError(
                "Tenant-scoped cache operation requires an active tenant context; "
                "use tenant_context(id), for_tenant(id), or platform()."
            )
    else:
        active = sm_context.tenant_id
        tid = active if (not sm_context.all_tenants and active) else default_tenant_id
    return f"{base}t:{tid}:"


def memo_dict(memo_ns: object) -> dict[str, MemoSlot] | None:
    return get_memo_namespace(memo_ns)


def invalidate_memo_key(memo_ns: object, full_key: str) -> None:
    ns = memo_dict(memo_ns)
    if ns is not None:
        ns.pop(full_key, None)


def invalidate_memo_prefix(memo_ns: object, prefix: str | None) -> None:
    ns = memo_dict(memo_ns)
    if ns is None:
        return
    if prefix is None:
        ns.clear()
        return
    for key in [k for k in ns if k.startswith(prefix)]:
        del ns[key]


async def read_entry_with_memo(
    store: CacheStore, memo_ns: object, full_key: str, *, memoized: bool
) -> StoredEntry | None:
    ns = memo_dict(memo_ns) if memoized else None
    if ns is not None and full_key in ns:
        slot = ns[full_key]
        if slot.entry is None:
            return None
        if slot.entry.is_fresh(utcnow()):
            return slot.entry
        ns.pop(full_key, None)
    entry = await store.get_entry(full_key)
    if ns is not None:
        ns[full_key] = MemoSlot(entry=entry)
    return entry


async def get_value_with_memo(
    store: CacheStore,
    memo_ns: object,
    full_key: str,
    default: Any,
    *,
    as_type: Any,
    memoized: bool,
) -> Any:
    ns = memo_dict(memo_ns) if memoized else None
    if ns is not None and full_key in ns:
        slot = ns[full_key]
        if slot.entry is None:
            return default
        if slot.entry.is_fresh(utcnow()):
            if as_type not in slot.decoded:
                slot.decoded[as_type] = decode_value(slot.entry.raw, as_type=as_type)
            return slot.decoded[as_type]
        ns.pop(full_key, None)
    entry = await store.get_entry(full_key)
    if entry is None or not entry.is_fresh(utcnow()):
        if ns is not None:
            ns[full_key] = MemoSlot(entry=entry)
        return default
    value = decode_value(entry.raw, as_type=as_type)
    if ns is not None:
        ns[full_key] = MemoSlot(entry=entry, decoded={as_type: value})
    return value


async def many_values(
    store: CacheStore, scope_prefix: str, keys: Sequence[str], *, as_type: Any
) -> dict[str, Any]:
    if not keys:
        return {}
    mapping = {key: f"{scope_prefix}{key}" for key in keys}
    entries = await store.many_entries(list(mapping.values()))
    now = utcnow()
    return {
        key: decode_value(entry.raw, as_type=as_type)
        for key, full_key in mapping.items()
        if (entry := entries.get(full_key)) is not None and entry.is_fresh(now)
    }


async def put_many_values(
    store: CacheStore,
    memo_ns: object,
    scope_prefix: str,
    items: Mapping[str, Any],
    ttl: Duration,
) -> None:
    if not items:
        return
    encoded = {f"{scope_prefix}{k}": encode_value(v) for k, v in items.items()}
    await store.put_many_entries(encoded, coerce_seconds(ttl))
    ns = memo_dict(memo_ns)
    if ns is not None:
        for full_key in encoded:
            ns.pop(full_key, None)


def bind_cache_invalidation(
    repo: Any,
    invalidation_bus: InvalidationBus,
    channel: str,
    key_fn: Callable[[Invalidation], str | None] | None,
) -> Callable[[Invalidation], Awaitable[None]]:
    async def _handler(invalidation: Invalidation) -> None:
        if key_fn is not None:
            target = key_fn(invalidation)
            if target is not None:
                await repo.forget(target)
            return
        await (repo.flush() if invalidation.key is None else repo.forget(invalidation.key))

    invalidation_bus.subscribe(channel, _handler)
    return _handler


__all__ = [
    "MemoSlot",
    "bind_cache_invalidation",
    "get_value_with_memo",
    "invalidate_memo_key",
    "invalidate_memo_prefix",
    "many_values",
    "memo_dict",
    "put_many_values",
    "read_entry_with_memo",
    "resolve_scope_prefix",
]
