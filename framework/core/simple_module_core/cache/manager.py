"""Named cache store registry, per-loop SWR tracking, and process-global state."""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import weakref
from collections.abc import Callable, Mapping
from typing import Any

from simple_module_core.access.tenancy import DEFAULT_TENANT_ID, TenancyMode
from simple_module_core.cache._coord import (
    RepoRuntime,
    drain_tracked_tasks,
)
from simple_module_core.cache._failover_link import build_store_links
from simple_module_core.cache._keys import app_scope_prefixes
from simple_module_core.cache._memo import invalidate_memo_prefixes
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache._types import CacheStore
from simple_module_core.cache.repository import CacheRepository
from simple_module_core.runtime.singleflight import SingleFlight

logger = logging.getLogger(__name__)
_MANAGERS: set[weakref.ref[CacheManager]] = set()


class CacheManager:
    """Owns named :class:`CacheStore` instances and loop-partitioned background SWR tasks."""

    def __init__(
        self,
        stores: Mapping[str, CacheStore],
        *,
        default_store: str = "default",
        prefix: str = "",
        tenancy_mode: TenancyMode = TenancyMode.SINGLE,
        default_tenant_id: str = DEFAULT_TENANT_ID,
    ) -> None:
        if not stores:
            raise ValueError("CacheManager requires at least one store")
        if default_store not in stores:
            raise ValueError(f"Default cache store {default_store!r} is not in {sorted(stores)}")
        self._stores = dict(stores)
        self._default_store = default_store
        self.prefix = prefix
        self.tenancy_mode = tenancy_mode
        self.default_tenant_id = default_tenant_id
        self._pid = os.getpid()
        self._coord_lock = threading.Lock()
        self._loop_coord: dict[tuple[str, int, int], tuple[SingleFlight, set[str]]] = {}
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._repos: dict[str, CacheRepository] = {}
        self._memo_links, self._store_trackers, self._synced_stores = build_store_links(
            self._stores
        )
        _MANAGERS.add(weakref.ref(self, _MANAGERS.discard))

    @classmethod
    def in_memory(
        cls,
        *,
        prefix: str = "",
        tenancy_mode: TenancyMode = TenancyMode.SINGLE,
        default_tenant_id: str = DEFAULT_TENANT_ID,
    ) -> CacheManager:
        """Build a manager backed by a fresh :class:`MemoryCacheStore`."""
        return cls(
            {"default": MemoryCacheStore()},
            default_store="default",
            prefix=prefix,
            tenancy_mode=tenancy_mode,
            default_tenant_id=default_tenant_id,
        )

    @property
    def store_names(self) -> tuple[str, ...]:
        return tuple(self._stores)

    def _ensure_pid(self) -> None:
        if os.getpid() != self._pid:
            self._reset_forked()

    def _coordination_for(self, target: str) -> tuple[SingleFlight, set[str]]:
        self._ensure_pid()
        key = (target, os.getpid(), id(asyncio.get_running_loop()))
        with self._coord_lock:
            pair = self._loop_coord.get(key)
            if pair is None:
                pair = (SingleFlight(), set())
                self._loop_coord[key] = pair
            return pair

    def _track_task(self, task: asyncio.Task[Any]) -> None:
        self._ensure_pid()
        with self._coord_lock:
            self._bg_tasks.add(task)

        def _done(done: asyncio.Task[Any]) -> None:
            self._ensure_pid()
            with self._coord_lock:
                self._bg_tasks.discard(done)
            if not done.cancelled():
                exc = done.exception()
                if exc is not None:
                    logger.warning("Background cache task failed (%s)", type(exc).__name__)

        task.add_done_callback(_done)

    def _reset_forked(self) -> None:
        self._pid = os.getpid()
        self._coord_lock = threading.Lock()
        self._loop_coord.clear()
        self._bg_tasks.clear()
        for store in self._stores.values():
            reset = getattr(store, "_reset_forked", None)
            if callable(reset):
                reset()

    def store(self, name: str | None = None, *, _process_bound: bool = False) -> CacheRepository:
        """Return a :class:`CacheRepository` bound to the named (or default) store."""
        target = self._default_store if name is None else name
        if target not in self._stores:
            raise KeyError(f"Unknown cache store {target!r}; known: {sorted(self._stores)}")
        repo = self._repos.get(target)
        if repo is None:
            store = self._stores[target]
            sync_store = self._synced_stores.get(id(store), store)
            tracker = self._store_trackers[id(store)]
            runtime = RepoRuntime(
                store=sync_store,
                tracker=tracker,
                task_tracker=self._track_task,
                memo_ns=("sm_cache", id(store)),
                memo_targets=self._memo_links[id(store)],
                coord_fn=lambda t=target: self._coordination_for(t),
            )
            repo = CacheRepository(
                sync_store,
                prefix=self.prefix,
                tenancy_mode=self.tenancy_mode,
                default_tenant_id=self.default_tenant_id,
                runtime=runtime,
            )
            self._repos[target] = repo
        if _process_bound:
            return repo._clone(process_store_name=target)
        return repo

    def default(self) -> CacheRepository:
        return self.store(None)

    def platform(self, name: str | None = None) -> CacheRepository:
        return self.store(name).platform()

    def for_tenant(self, tenant_id: str, name: str | None = None) -> CacheRepository:
        return self.store(name).for_tenant(tenant_id)

    async def flush_app(self, store: str | None = None) -> int:
        """Flush all platform and tenant entries belonging to this manager's app prefix."""
        repo = self.store(store)
        deleted = 0
        for prefix in app_scope_prefixes(self.prefix):
            async with repo._runtime.tracker.flush_guard(prefix):
                try:
                    deleted += int(await repo.store.flush(prefix=prefix))
                finally:
                    invalidate_memo_prefixes(repo._runtime.memo_targets, prefix)
        return deleted

    async def flush_all(self, store: str | None = None) -> int:
        """Administrative whole-store flush across every prefix and tenant."""
        repo = self.store(store)
        async with repo._runtime.tracker.flush_guard(None):
            try:
                return int(await repo.store.flush(prefix=None))
            finally:
                invalidate_memo_prefixes(repo._runtime.memo_targets, None)

    async def prune(self, store: str | None = None) -> int:
        """Prune expired entries from the target (or default) store."""
        return int(await self.store(store).prune())

    async def drain_background(self, *, cancel: bool = False) -> None:
        """Wait for (or cancel and await) all tracked SWR background refresh tasks."""
        await drain_tracked_tasks(self._coord_lock, self._bg_tasks, cancel=cancel)

    async def aclose(self) -> None:
        """Drain background SWR refreshes and close every unique configured store."""
        await self.drain_background(cancel=True)
        seen: set[int] = set()
        first_error: Exception | None = None
        for store in self._stores.values():
            if id(store) in seen:
                continue
            seen.add(id(store))
            try:
                await store.aclose()
            except Exception as exc:
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            raise first_error


_manager: CacheManager = CacheManager.in_memory()
_lock = threading.RLock()
_listeners: set[Callable[[CacheManager], None]] = set()


def _reset_after_fork() -> None:
    global _lock
    _lock = threading.RLock()
    for ref in tuple(_MANAGERS):
        mgr = ref()
        if mgr is not None:
            mgr._reset_forked()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_after_fork)


def _add_cache_listener(cb: Callable[[CacheManager], None]) -> None:
    with _lock:
        _listeners.add(cb)


def _remove_cache_listener(cb: Callable[[CacheManager], None]) -> None:
    with _lock:
        _listeners.discard(cb)


def configure_cache(manager: CacheManager | None) -> CacheManager:
    """Install the process-wide :class:`CacheManager`; ``None`` resets to in-memory."""
    global _manager
    with _lock:
        _manager = manager if manager is not None else CacheManager.in_memory()
        installed = _manager
        listeners = tuple(_listeners)
    for cb in listeners:
        cb(installed)
    return installed


def reset_cache_manager() -> None:
    """Discard process cache configuration and install a fresh in-memory manager."""
    configure_cache(None)


def get_cache_manager() -> CacheManager:
    """Return the process-wide :class:`CacheManager`."""
    return _manager


def get_cache(store: str | None = None) -> CacheRepository:
    """Return the default (or named) :class:`CacheRepository`."""
    return _manager.store(store, _process_bound=True)


__all__ = [
    "CacheManager",
    "configure_cache",
    "get_cache",
    "get_cache_manager",
    "reset_cache_manager",
]
