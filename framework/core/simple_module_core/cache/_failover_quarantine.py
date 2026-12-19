"""Per-member read quarantine state for unresolved and compacted failover cutoffs."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from simple_module_core.cache._keys import scope_prefix_of
from simple_module_core.cache._types import StoredEntry

type KeySpec = tuple[int | None, bool]
type FlushSpec = tuple[int | None, int | None, bool]
type InFlightReplay = tuple[list[tuple[str | None, FlushSpec]], list[tuple[str, KeySpec]]]


def _cmp_ge(store: object, a: int, b: int) -> bool:
    checker = getattr(store, "is_stamp_after_or_equal", None)
    return bool(checker(a, b)) if callable(checker) else a >= b


def _same_epoch(store: object, a: int | None, b: int | None) -> bool:
    if a is None or b is None:
        return True
    fn = getattr(store, "same_epoch", None)
    return bool(fn(a, b)) if callable(fn) else True


def stamp_pair_order(
    store: object, a: int | None, b: int | None
) -> tuple[int | None, int | None, bool]:
    """Return ``(min, max, need_recover)`` using store-aware stamp ordering."""
    if a is None and b is None:
        return (None, None, True)
    if a is None:
        return (b, b, True)
    if b is None:
        return (a, a, True)
    a_ge_b = _cmp_ge(store, a, b)
    b_ge_a = _cmp_ge(store, b, a)
    if a_ge_b and b_ge_a:
        return (a, a, False)
    if a_ge_b:
        return (b, a, False)
    if b_ge_a:
        return (a, b, False)
    return (None, None, True)


def same_epoch_opt(store: object, a: int | None, b: int | None) -> bool:
    return _same_epoch(store, a, b)


def max_opt(a: int | None, b: int | None, store: object = None) -> tuple[int | None, bool]:
    if a is None:
        return b, b is not None
    if b is None:
        return a, True
    _, hi, need_r = stamp_pair_order(store, a, b)
    return hi, need_r


def min_opt(a: int | None, b: int | None, store: object = None) -> tuple[int | None, bool]:
    if a is None or b is None:
        return (a if b is None else b), True
    lo, _, need_r = stamp_pair_order(store, a, b)
    return lo, need_r


def merge_key_spec(prev: KeySpec | None, new: KeySpec, store: object = None) -> KeySpec:
    if prev is None:
        return new
    s1, q1 = prev
    s2, q2 = new
    if s1 is None:
        return (s2, True)
    if s2 is None:
        return (s1, True)
    hi, inc = max_opt(s1, s2, store)
    return (hi, q1 or q2 or inc)


def merge_flush_spec(prev: FlushSpec | None, new: FlushSpec, store: object = None) -> FlushSpec:
    if prev is None:
        return new
    d1, q1, r1 = prev
    d2, q2, r2 = new
    if q1 is None and q2 is None:
        hi, inc = max_opt(d1, d2, store)
        q = None if _same_epoch(store, d1, d2) else hi
        return (hi, q, r1 or r2 or inc or d1 is None or d2 is None)
    if q2 is None:
        if d2 is not None and (
            q1 is None or (_same_epoch(store, d2, q1) and _cmp_ge(store, d2, q1))
        ):
            q = None if _same_epoch(store, d1, d2) else d2
            return (d2, q, r1 or r2)
        hi, inc = max_opt(d1, d2, store)
        new_q, inc_q = max_opt(q1, d2, store)
        return (hi, new_q, r1 or r2 or inc or inc_q or d2 is None)
    if q1 is None:
        hi, inc = max_opt(d1, d2, store)
        if _same_epoch(store, d1, q2):
            return (hi, q2, r1 or r2 or inc)
        new_q, inc_q = max_opt(q2, d1, store)
        return (hi, new_q, r1 or r2 or inc or inc_q)
    d, inc_d = min_opt(d1, d2, store)
    q, inc_q = max_opt(q1, q2, store)
    return (d, q, r1 or r2 or inc_d or inc_q)


class QuarantineState:
    """Blocks serving potentially stale entries from recovered members after blind windows."""

    def __init__(self, count: int) -> None:
        self._keys: list[dict[str, int]] = [{} for _ in range(count)]
        self._prefixes: list[dict[str | None, int]] = [{} for _ in range(count)]

    def reset_member(self, idx: int) -> None:
        self._keys[idx].clear()
        self._prefixes[idx].clear()

    def clear_key(self, idx: int, key: str) -> None:
        self._keys[idx].pop(key, None)

    @staticmethod
    def _stricter(store: object, prev: int | None, new: int) -> int:
        if prev is None:
            return new
        checker = getattr(store, "is_stamp_after_or_equal", None)
        if callable(checker):
            if checker(new, prev):
                return new
            if checker(prev, new):
                return prev
            return new  # New epoch supersedes older epoch on Redis sequence loss.
        return max(prev, new)

    def mark_key(self, idx: int, store: object, key: str, watermark: int, *, cap: int) -> None:
        self._keys[idx][key] = self._stricter(store, self._keys[idx].get(key), watermark)
        if len(self._keys[idx]) > cap:
            self.compact_keys(idx, store)

    def mark_prefix(self, idx: int, store: object, prefix: str | None, watermark: int) -> None:
        updated = self._stricter(store, self._prefixes[idx].get(prefix), watermark)
        self._prefixes[idx][prefix] = updated
        for key in list(self._keys[idx]):
            if (prefix is None or key.startswith(prefix)) and self._allows(
                store, updated, self._keys[idx][key]
            ):
                del self._keys[idx][key]

    def compact_keys(self, idx: int, store: object) -> None:
        scopes: dict[str, int] = {}
        for key, watermark in self._keys[idx].items():
            scope = scope_prefix_of(key)
            scopes[scope] = self._stricter(store, scopes.get(scope), watermark)
        self._keys[idx].clear()
        for scope, watermark in scopes.items():
            self.mark_prefix(idx, store, scope, watermark)

    @staticmethod
    def _allows(store: object, entry_stamp: int | None, watermark: int) -> bool:
        checker = getattr(store, "is_stamp_after_or_equal", None)
        if callable(checker):
            return bool(checker(entry_stamp, watermark))
        return entry_stamp is not None and entry_stamp >= watermark

    def is_blocked(self, idx: int, store: object, key: str, entry: StoredEntry | None) -> bool:
        if entry is None:
            return False
        blocked = False
        kw = self._keys[idx].get(key)
        if kw is not None:
            if self._allows(store, entry.write_stamp, kw):
                del self._keys[idx][key]
            else:
                blocked = True
        for prefix, pw in self._prefixes[idx].items():
            if (prefix is None or key.startswith(prefix)) and not self._allows(
                store, entry.write_stamp, pw
            ):
                blocked = True
        return blocked

    def filter_entry(
        self, idx: int, store: object, key: str, entry: StoredEntry | None
    ) -> StoredEntry | None:
        return None if self.is_blocked(idx, store, key, entry) else entry

    async def filter_entry_async(
        self, idx: int, store: object, key: str, entry: StoredEntry | None
    ) -> StoredEntry | None:
        if entry is not None and self.is_blocked(idx, store, key, entry):
            refresh = getattr(store, "refresh_epoch_for_stamp", None)
            if callable(refresh):
                await refresh(entry.write_stamp)
                if not self.is_blocked(idx, store, key, entry):
                    return entry
            return None
        return entry

    async def filter_many_async(
        self, idx: int, store: object, entries: dict[str, StoredEntry]
    ) -> dict[str, StoredEntry]:
        out: dict[str, StoredEntry] = {}
        for k, entry in entries.items():
            filtered = await self.filter_entry_async(idx, store, k, entry)
            if filtered is not None:
                out[k] = filtered
        return out

    async def purge_before_mutation(self, idx: int, store: object, keys: Sequence[str]) -> None:
        """Evict any stale quarantined row before conditional read-modify-write ops."""
        forget_unless = getattr(store, "forget_unless_allowed", None)
        forget_stale = getattr(store, "forget_if_stale", None)
        if not callable(forget_unless) and not callable(forget_stale):
            return
        for key in keys:
            watermarks: list[int] = []
            if (kw := self._keys[idx].get(key)) is not None:
                watermarks.append(kw)
            for prefix, pw in self._prefixes[idx].items():
                if prefix is None or key.startswith(prefix):
                    watermarks.append(pw)
            if not watermarks:
                continue
            strict: int | None = None
            for wm in watermarks:
                strict = self._stricter(store, strict, wm)
            assert strict is not None
            if callable(forget_unless):
                await forget_unless(key, (strict,))
            elif callable(forget_stale):
                await forget_stale(key, strict)


def merge_flush_locked(
    pending_flushes: list[str | None],
    flush_cutoffs: dict[str | None, FlushSpec],
    prefix: str | None,
    spec: FlushSpec,
    store: object = None,
) -> None:
    if prefix not in pending_flushes:
        pending_flushes.append(prefix)
    flush_cutoffs[prefix] = merge_flush_spec(flush_cutoffs.get(prefix), spec, store)


def restore_forked_replays(
    pending_flushes: list[list[str | None]],
    flush_cutoffs: list[dict[str | None, FlushSpec]],
    pending_forgets: list[dict[str, KeySpec]],
    active_replays: list[Any],
    in_flight_items: list[InFlightReplay | None],
    stores: Sequence[object] = (),
) -> None:
    """Clear inherited parent replay ownership in a forked child and restore its work."""
    for idx, snapshot in enumerate(in_flight_items):
        active_replays[idx] = None
        if snapshot is None:
            continue
        flushes, keys = snapshot
        in_flight_items[idx] = None
        store = stores[idx] if idx < len(stores) else None
        for pfx, spec in flushes:
            merge_flush_locked(pending_flushes[idx], flush_cutoffs[idx], pfx, spec, store)
        for k, kspec in keys:
            pending_forgets[idx][k] = merge_key_spec(pending_forgets[idx].get(k), kspec, store)


__all__ = [
    "FlushSpec",
    "InFlightReplay",
    "KeySpec",
    "QuarantineState",
    "max_opt",
    "merge_flush_locked",
    "merge_flush_spec",
    "merge_key_spec",
    "min_opt",
    "restore_forked_replays",
    "same_epoch_opt",
    "stamp_pair_order",
]
