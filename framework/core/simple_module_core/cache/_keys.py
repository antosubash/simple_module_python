"""Unambiguous key encoding, length validation, lease naming, and fill-epoch tracking."""

from __future__ import annotations

import asyncio
import hashlib
import os
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from simple_module_core.access.tenancy import (
    MissingTenantError,
    TenancyMode,
    is_valid_tenant_id,
)
from simple_module_core.cache._types import (
    CACHE_KEY_MAX_LENGTH,
    LEASE_NAME_MAX_LENGTH,
    Scope,
)
from simple_module_core.runtime.context import sm_context


def encode_segment(value: str) -> str:
    """Escape ``%`` and ``:`` so tenant/app segments never collide across ``:`` boundaries."""
    return value.replace("%", "%25").replace(":", "%3A")


def app_scope_prefixes(prefix: str) -> tuple[str, ...]:
    """Return all key prefixes belonging to one application namespace."""
    cleaned = prefix.strip(":")
    if cleaned:
        return (f"a:{encode_segment(cleaned)}:",)
    return ("p:", "t:")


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
    # Scoped keys start with a:/p:/t:, so 'h:' hash names never collide with unhashed ones.
    return f"cache:{kind}:h:{digest}"


@dataclass(slots=True)
class _ActiveFill:
    epoch: int
    waiters: int = 0


class InvalidationTracker:
    """Tracks per-key invalidation epochs only while fills are in flight (zero memory leak)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: dict[str, _ActiveFill] = {}

    def begin(self, full_key: str) -> int:
        with self._lock:
            slot = self._active.get(full_key)
            if slot is None:
                slot = _ActiveFill(epoch=0, waiters=0)
                self._active[full_key] = slot
            slot.waiters += 1
            return slot.epoch

    def end(self, full_key: str) -> None:
        with self._lock:
            slot = self._active.get(full_key)
            if slot is None:
                return
            slot.waiters -= 1
            if slot.waiters <= 0:
                del self._active[full_key]

    def is_valid(self, full_key: str, started_epoch: int) -> bool:
        with self._lock:
            slot = self._active.get(full_key)
            return slot is not None and slot.epoch == started_epoch

    def bump_key(self, full_key: str) -> None:
        with self._lock:
            slot = self._active.get(full_key)
            if slot is not None:
                slot.epoch += 1

    def bump_prefix(self, prefix: str | None) -> None:
        with self._lock:
            for full_key, slot in self._active.items():
                if prefix is None or full_key.startswith(prefix):
                    slot.epoch += 1


@dataclass
class RepoRuntime:
    """Shared coordination, invalidation epoch, and memo wiring across cloned repo views."""

    store: Any
    tracker: InvalidationTracker = field(default_factory=InvalidationTracker)
    task_tracker: Callable[[asyncio.Task[Any]], None] | None = None
    memo_ns: object = field(default=None)
    memo_targets: tuple[object, ...] = field(default=())
    coord_fn: Callable[[], tuple[Any, set[str]]] | None = None
    _loop_state: dict[tuple[int, int], tuple[Any, set[str]]] = field(default_factory=dict)
    _local_tasks: set[asyncio.Task[Any]] = field(default_factory=set)

    def __post_init__(self) -> None:
        if self.memo_ns is None:
            self.memo_ns = ("sm_cache", id(self.store))
        if not self.memo_targets:
            self.memo_targets = (self.memo_ns,)

    def coordination(self) -> tuple[Any, set[str]]:
        if self.coord_fn is not None:
            return self.coord_fn()
        from simple_module_core.runtime.singleflight import SingleFlight

        key = (os.getpid(), id(asyncio.get_running_loop()))
        pair = self._loop_state.get(key)
        if pair is None:
            pair = (SingleFlight(), set())
            self._loop_state[key] = pair
        return pair

    def spawn_task(self, task: asyncio.Task[Any]) -> None:
        if self.task_tracker is not None:
            self.task_tracker(task)
            return
        self._local_tasks.add(task)
        task.add_done_callback(self._local_tasks.discard)


def build_memo_links(stores: Mapping[str, Any]) -> dict[int, tuple[object, ...]]:
    ns_by_id = {id(s): ("sm_cache", id(s)) for s in stores.values()}
    links: dict[int, set[object]] = {sid: {ns} for sid, ns in ns_by_id.items()}
    for store in stores.values():
        members = getattr(store, "stores", ())
        if not members:
            continue
        parent_ns = ns_by_id[id(store)]
        for member in members:
            if id(member) in links:
                links[id(store)].add(ns_by_id[id(member)])
                links[id(member)].add(parent_ns)
    return {sid: tuple(targets) for sid, targets in links.items()}


async def drain_tracked_tasks(
    lock: threading.Lock, tasks: set[asyncio.Task[Any]], *, cancel: bool
) -> None:
    current = asyncio.get_running_loop()
    while True:
        with lock:
            pending = tuple(tasks)
        if not pending:
            return
        same_loop = [t for t in pending if t.get_loop() is current]
        foreign = [t for t in pending if t.get_loop() is not current]
        if same_loop:
            if cancel:
                for task in same_loop:
                    task.cancel()
            await asyncio.gather(*same_loop, return_exceptions=True)
        for task in foreign:
            task_loop = task.get_loop()
            if task_loop.is_closed():
                with lock:
                    tasks.discard(task)
                continue
            if cancel:
                try:
                    task_loop.call_soon_threadsafe(task.cancel)
                except RuntimeError:
                    with lock:
                        tasks.discard(task)
                    continue
            if not task_loop.is_running():
                with lock:
                    tasks.discard(task)
                continue
            await asyncio.sleep(0.01)


__all__ = [
    "InvalidationTracker",
    "RepoRuntime",
    "app_scope_prefixes",
    "build_full_key",
    "build_memo_links",
    "drain_tracked_tasks",
    "encode_segment",
    "lease_name_for_cache",
    "resolve_scope_prefix",
]
