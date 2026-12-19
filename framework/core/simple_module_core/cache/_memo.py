"""Request-scoped memoization and invalidation helpers for :class:`CacheRepository`."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from simple_module_core.cache._codec import decode_value, encode_value, type_cache_key
from simple_module_core.cache._keys import build_full_key
from simple_module_core.cache._types import CacheStore, Duration, StoredEntry, coerce_seconds
from simple_module_core.eventing.invalidation import Invalidation, InvalidationBus
from simple_module_core.runtime.datetimes import utcnow
from simple_module_core.runtime.memo import get_memo_namespace

_UNSET = object()
_MEMO_GENS_KEY = object()


@dataclass(slots=True)
class MemoSlot:
    entry: StoredEntry | None
    decoded: dict[Any, Any] = field(default_factory=dict)


def memo_dict(memo_ns: object) -> dict[Any, Any] | None:
    return get_memo_namespace(memo_ns)


def _gens(ns: dict[Any, Any]) -> dict[str, int]:
    gens = ns.get(_MEMO_GENS_KEY)
    if gens is None:
        gens = {}
        ns[_MEMO_GENS_KEY] = gens
    return gens


def _bump_memo_gen(ns: dict[Any, Any], full_key: str) -> None:
    gens = _gens(ns)
    gens[full_key] = gens.get(full_key, 0) + 1


def invalidate_memo_keys(memo_targets: Sequence[object], full_key: str) -> None:
    for target in memo_targets:
        ns = memo_dict(target)
        if ns is not None:
            _bump_memo_gen(ns, full_key)
            ns.pop(full_key, None)


def invalidate_memo_prefixes(memo_targets: Sequence[object], prefix: str | None) -> None:
    for target in memo_targets:
        ns = memo_dict(target)
        if ns is None:
            continue
        if prefix is None:
            old_gens = ns.get(_MEMO_GENS_KEY, {})
            ns.clear()
            bumped = {k: v + 1 for k, v in old_gens.items()}
            bumped["*"] = old_gens.get("*", 0) + 1
            ns[_MEMO_GENS_KEY] = bumped
            continue
        gens = _gens(ns)
        gens[f"prefix:{prefix}"] = gens.get(f"prefix:{prefix}", 0) + 1
        for key in [k for k in ns if isinstance(k, str) and k.startswith(prefix)]:
            _bump_memo_gen(ns, key)
            del ns[key]


def _gen_token(ns: dict[Any, Any], full_key: str) -> tuple[int, int]:
    gens = _gens(ns)
    prefix_sum = sum(
        v
        for k, v in gens.items()
        if k == "*" or (k.startswith("prefix:") and full_key.startswith(k[7:]))
    )
    return gens.get(full_key, 0), prefix_sum


def memo_gen_token(memo_ns: object, full_key: str) -> tuple[int, int] | None:
    ns = memo_dict(memo_ns)
    return None if ns is None else _gen_token(ns, full_key)


def update_memo_entry(
    memo_ns: object,
    full_key: str,
    entry: StoredEntry | None,
    *,
    as_type: Any = None,
    decoded: Any = _UNSET,
    expected_gen: tuple[int, int] | None = None,
) -> None:
    ns = memo_dict(memo_ns)
    if ns is None:
        return
    if expected_gen is not None and _gen_token(ns, full_key) != expected_gen:
        return
    _bump_memo_gen(ns, full_key)
    decoded_map = {} if decoded is _UNSET else {type_cache_key(as_type): decoded}
    ns[full_key] = MemoSlot(entry=entry, decoded=decoded_map)


async def read_entry_with_memo(
    store: CacheStore, memo_ns: object, full_key: str, *, memoized: bool
) -> StoredEntry | None:
    ns = memo_dict(memo_ns) if memoized else None
    if ns is not None and full_key in ns:
        slot = ns[full_key]
        if slot.entry is None:
            return None
        if slot.entry.is_fresh(slot.entry.effective_now(utcnow())):
            return slot.entry
        ns.pop(full_key, None)
    gen_before = _gen_token(ns, full_key) if ns is not None else None
    entry = await store.get_entry(full_key)
    if ns is not None and _gen_token(ns, full_key) == gen_before:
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
        if slot.entry.is_fresh(slot.entry.effective_now(utcnow())):
            tkey = type_cache_key(as_type)
            if tkey not in slot.decoded:
                slot.decoded[tkey] = decode_value(slot.entry.raw, as_type=as_type)
            return slot.decoded[tkey]
        ns.pop(full_key, None)
    gen_before = _gen_token(ns, full_key) if ns is not None else None
    entry = await store.get_entry(full_key)
    if entry is None or not entry.is_fresh(entry.effective_now(utcnow())):
        if ns is not None and _gen_token(ns, full_key) == gen_before:
            ns[full_key] = MemoSlot(entry=entry)
        return default
    value = decode_value(entry.raw, as_type=as_type)
    if ns is not None and _gen_token(ns, full_key) == gen_before:
        ns[full_key] = MemoSlot(entry=entry, decoded={type_cache_key(as_type): value})
    return value


async def many_values(
    store: CacheStore, scope_prefix: str, keys: Sequence[str], *, as_type: Any
) -> dict[str, Any]:
    if not keys:
        return {}
    mapping = {key: build_full_key(scope_prefix, key) for key in keys}
    entries = await store.many_entries(list(mapping.values()))
    fallback_now = utcnow()
    return {
        key: decode_value(entry.raw, as_type=as_type)
        for key, full_key in mapping.items()
        if (entry := entries.get(full_key)) is not None
        and entry.is_fresh(entry.effective_now(fallback_now))
    }


async def put_many_values(
    store: CacheStore,
    memo_targets: Sequence[object],
    scope_prefix: str,
    items: Mapping[str, Any],
    ttl: Duration,
    *,
    tracker: Any = None,
) -> list[str]:
    if not items:
        return []
    encoded = {build_full_key(scope_prefix, k): encode_value(v) for k, v in items.items()}
    ttl_s = coerce_seconds(ttl)
    if tracker is None:
        await store.put_many_entries(encoded, ttl_s)
    else:
        async with tracker.publish_many_guard(list(encoded)):
            for fk in encoded:
                tracker.bump_key(fk)
            await store.put_many_entries(encoded, ttl_s)
            for fk in encoded:
                tracker.bump_key(fk)
    for target in memo_targets:
        ns = memo_dict(target)
        if ns is not None:
            for full_key in encoded:
                _bump_memo_gen(ns, full_key)
                ns.pop(full_key, None)
    return list(encoded)


def resolve_live_repo(repo: Any) -> Any:
    store_name = repo._process_store_name
    if store_name is None:
        return repo
    from simple_module_core.cache.manager import get_cache_manager

    live = get_cache_manager().store(store_name)
    if repo._scope == "platform":
        live = live.platform()
    elif repo._tenant_id is not None:
        live = live.for_tenant(repo._tenant_id)
    return live.memo() if repo._memoized else live


def bind_cache_invalidation(
    repo: Any,
    invalidation_bus: InvalidationBus,
    channel: str,
    key_fn: Callable[[Invalidation], str | None] | None,
    *,
    tenant_fn: Callable[[Invalidation], str | None] | None = None,
) -> Callable[[Invalidation], Awaitable[None]]:
    async def _handler(invalidation: Invalidation) -> None:
        target_repo = resolve_live_repo(repo)
        if target_repo._scope == "tenant":
            tid = tenant_fn(invalidation) if tenant_fn is not None else invalidation.tenant_id
            if target_repo._tenant_id is not None:
                if (tid is not None and tid != target_repo._tenant_id) or (
                    tenant_fn is not None and tid is None
                ):
                    return
            else:
                if tenant_fn is not None and tid is None:
                    return
                if tid is not None:
                    target_repo = target_repo.for_tenant(tid)
        if key_fn is not None:
            target = key_fn(invalidation)
            if target is not None:
                await target_repo.forget(target)
            return
        await (
            target_repo.flush()
            if invalidation.key is None
            else target_repo.forget(invalidation.key)
        )

    invalidation_bus.subscribe(channel, _handler)
    return _handler


__all__ = [
    "MemoSlot",
    "bind_cache_invalidation",
    "get_value_with_memo",
    "invalidate_memo_keys",
    "invalidate_memo_prefixes",
    "many_values",
    "memo_dict",
    "memo_gen_token",
    "put_many_values",
    "read_entry_with_memo",
    "update_memo_entry",
]
