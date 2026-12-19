"""Per-loop coordination, invalidation epoch tracking, and background task draining."""

from __future__ import annotations

import asyncio
import contextlib
import os
import threading
from collections.abc import AsyncGenerator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class _ActiveFill:
    epoch: int
    waiters: int = 0


class InvalidationTracker:
    """Tracks per-key invalidation epochs and coordinates publish vs flush guards."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: dict[str, _ActiveFill] = {}
        self._guards: dict[tuple[int, int, str], tuple[asyncio.Lock, int]] = {}
        self._flushes: dict[tuple[int, int], list[tuple[str | None, asyncio.Event]]] = {}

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

    @contextlib.asynccontextmanager
    async def publish_guard(self, full_key: str) -> AsyncGenerator[None]:
        async with self.publish_many_guard((full_key,)):
            yield

    @contextlib.asynccontextmanager
    async def publish_many_guard(self, full_keys: Sequence[str]) -> AsyncGenerator[None]:
        pid, lid = os.getpid(), id(asyncio.get_running_loop())
        ordered = sorted(set(full_keys))
        while True:
            with self._lock:
                blocking = [
                    ev
                    for pfx, ev in self._flushes.get((pid, lid), ())
                    if pfx is None or any(fk.startswith(pfx) for fk in ordered)
                ]
                if not blocking:
                    locks = [(fk, self._acquire_key_lock_locked((pid, lid, fk))) for fk in ordered]
                    break
            await asyncio.gather(*(ev.wait() for ev in blocking))
        try:
            async with contextlib.AsyncExitStack() as stack:
                for _fk, lock in locks:
                    await stack.enter_async_context(lock)
                yield
        finally:
            with self._lock:
                for fk, _lock in locks:
                    self._release_key_lock_locked((pid, lid, fk))

    def _acquire_key_lock_locked(self, gkey: tuple[int, int, str]) -> asyncio.Lock:
        entry = self._guards.get(gkey)
        lock, count = (asyncio.Lock(), 0) if entry is None else entry
        self._guards[gkey] = (lock, count + 1)
        return lock

    def _release_key_lock_locked(self, gkey: tuple[int, int, str]) -> None:
        cur_lock, cur_count = self._guards[gkey]
        if cur_count <= 1:
            del self._guards[gkey]
        else:
            self._guards[gkey] = (cur_lock, cur_count - 1)

    @contextlib.asynccontextmanager
    async def flush_guard(self, prefix: str | None) -> AsyncGenerator[None]:
        pid, lid = os.getpid(), id(asyncio.get_running_loop())
        ev = asyncio.Event()
        entry = (prefix, ev)
        with self._lock:
            self._flushes.setdefault((pid, lid), []).append(entry)
            self._bump_prefix_locked(prefix)
            active_locks = [
                lock
                for (gpid, glid, fk), (lock, _) in self._guards.items()
                if gpid == pid and glid == lid and (prefix is None or fk.startswith(prefix))
            ]
        try:
            for lock in active_locks:
                async with lock:
                    pass
            yield
        finally:
            with self._lock:
                self._bump_prefix_locked(prefix)
                flushes = self._flushes.get((pid, lid))
                if flushes and entry in flushes:
                    flushes.remove(entry)
                    if not flushes:
                        del self._flushes[(pid, lid)]
            ev.set()

    def _bump_prefix_locked(self, prefix: str | None) -> None:
        for full_key, slot in self._active.items():
            if prefix is None or full_key.startswith(prefix):
                slot.epoch += 1


@dataclass
class RepoRuntime:
    """Shared coordination, invalidation epoch, and memo wiring across cloned repo views."""

    store: Any
    tracker: InvalidationTracker = field(default_factory=InvalidationTracker)
    task_tracker: Any = None
    memo_ns: object = field(default=None)
    memo_targets: tuple[object, ...] = field(default=())
    coord_fn: Any = None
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


def build_store_links(
    stores: Mapping[str, Any],
) -> tuple[dict[int, tuple[object, ...]], dict[int, InvalidationTracker]]:
    ns_by_id = {id(s): ("sm_cache", id(s)) for s in stores.values()}
    links: dict[int, set[object]] = {sid: {ns} for sid, ns in ns_by_id.items()}
    trackers: dict[int, InvalidationTracker] = {
        id(s): InvalidationTracker() for s in stores.values()
    }
    for store in stores.values():
        members = getattr(store, "stores", ())
        if not members:
            continue
        parent_ns = ns_by_id[id(store)]
        shared_tracker = trackers[id(store)]
        for member in members:
            if id(member) in links:
                links[id(store)].add(ns_by_id[id(member)])
                links[id(member)].add(parent_ns)
                trackers[id(member)] = shared_tracker
    return {sid: tuple(targets) for sid, targets in links.items()}, trackers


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
    "build_store_links",
    "drain_tracked_tasks",
]
