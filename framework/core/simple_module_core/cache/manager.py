"""Named cache store registry, background SWR tracking, and process-global state."""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from collections.abc import Callable, Mapping
from typing import Any

from simple_module_core.access.tenancy import DEFAULT_TENANT_ID, TenancyMode
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache._types import CacheStore
from simple_module_core.cache.repository import CacheRepository
from simple_module_core.runtime.singleflight import SingleFlight

logger = logging.getLogger(__name__)


class CacheManager:
    """Owns named :class:`CacheStore` instances and tracks background SWR tasks."""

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
        self.prefix = prefix.strip(":")
        self.tenancy_mode = tenancy_mode
        self.default_tenant_id = default_tenant_id
        self._single_flights: dict[str, SingleFlight] = {}
        self._swr_inflight: dict[str, set[str]] = {}
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._repos: dict[str, CacheRepository] = {}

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

    def _track_task(self, task: asyncio.Task[Any]) -> None:
        self._bg_tasks.add(task)

        def _done(done: asyncio.Task[Any]) -> None:
            self._bg_tasks.discard(done)
            if done.cancelled():
                return
            exc = done.exception()
            if exc is not None:
                logger.warning("Background cache task failed (%s)", type(exc).__name__)

        task.add_done_callback(_done)

    def store(self, name: str | None = None) -> CacheRepository:
        """Return a :class:`CacheRepository` bound to the named (or default) store."""
        target = self._default_store if name is None else name
        if target not in self._stores:
            raise KeyError(f"Unknown cache store {target!r}; known: {sorted(self._stores)}")
        repo = self._repos.get(target)
        if repo is None:
            sf = self._single_flights.setdefault(target, SingleFlight())
            inflight = self._swr_inflight.setdefault(target, set())
            repo = CacheRepository(
                self._stores[target],
                prefix=self.prefix,
                tenancy_mode=self.tenancy_mode,
                default_tenant_id=self.default_tenant_id,
                single_flight=sf,
                swr_inflight=inflight,
                task_tracker=self._track_task,
            )
            self._repos[target] = repo
        return repo

    def default(self) -> CacheRepository:
        return self.store(None)

    def platform(self, name: str | None = None) -> CacheRepository:
        return self.store(name).platform()

    def for_tenant(self, tenant_id: str, name: str | None = None) -> CacheRepository:
        return self.store(name).for_tenant(tenant_id)

    async def drain_background(self, *, cancel: bool = False) -> None:
        """Wait for (or cancel and await) all tracked SWR background refresh tasks."""
        while self._bg_tasks:
            pending = tuple(self._bg_tasks)
            if cancel:
                for task in pending:
                    task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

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
    return _manager.store(store)


__all__ = [
    "CacheManager",
    "configure_cache",
    "get_cache",
    "get_cache_manager",
    "reset_cache_manager",
]
