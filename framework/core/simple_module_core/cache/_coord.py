"""Cross-loop coordination, invalidation epoch tracking, and background task draining."""

from __future__ import annotations

import asyncio
import contextlib
import os
import threading
from collections import deque
from collections.abc import AsyncGenerator, Mapping, Sequence
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any


async def await_cross_loop_future(fut: Future[None]) -> None:
    """Await a thread-safe :class:`concurrent.futures.Future` without cancelling it."""
    if fut.done():
        return
    loop = asyncio.get_running_loop()
    done_ev = asyncio.Event()

    def _notify(
        _f: Future[None],
        lp: asyncio.AbstractEventLoop = loop,
        ev: asyncio.Event = done_ev,
    ) -> None:
        if not lp.is_closed():
            lp.call_soon_threadsafe(ev.set)

    fut.add_done_callback(_notify)
    await done_ev.wait()


@dataclass(slots=True)
class _ActiveFill:
    epoch: int
    waiters: int = 0


class InvalidationTracker:
    """Tracks per-key invalidation epochs and coordinates publish vs flush across loops."""

    def __init__(self) -> None:
        self._pid = os.getpid()
        self._lock = threading.Lock()
        self._active: dict[str, _ActiveFill] = {}
        self._key_queues: dict[str, deque[Future[None]]] = {}
        self._flushes: list[tuple[str | None, Future[None]]] = []

    def _reset_if_forked_locked(self) -> None:
        cur = os.getpid()
        if cur != self._pid:
            self._pid = cur
            self._active.clear()
            self._key_queues.clear()
            self._flushes.clear()

    def begin(self, full_key: str) -> int:
        with self._lock:
            self._reset_if_forked_locked()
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
            self._bump_prefix_locked(prefix)

    @contextlib.asynccontextmanager
    async def publish_guard(self, full_key: str) -> AsyncGenerator[None]:
        async with self.publish_many_guard((full_key,)):
            yield

    @contextlib.asynccontextmanager
    async def publish_many_guard(self, full_keys: Sequence[str]) -> AsyncGenerator[None]:
        ordered = sorted(set(full_keys))
        if not ordered:
            yield
            return
        while True:
            with self._lock:
                self._reset_if_forked_locked()
                blocking = [
                    fut
                    for pfx, fut in self._flushes
                    if pfx is None or any(fk.startswith(pfx) for fk in ordered)
                ]
                if not blocking:
                    claims: list[tuple[str, Future[None]]] = []
                    for fk in ordered:
                        fut: Future[None] = Future()
                        self._key_queues.setdefault(fk, deque()).append(fut)
                        claims.append((fk, fut))
                    break
            await asyncio.gather(*(await_cross_loop_future(f) for f in blocking))
        try:
            for fk, mine in claims:
                while True:
                    with self._lock:
                        q = self._key_queues[fk]
                        if q[0] is mine:
                            break
                        head = q[0]
                    await await_cross_loop_future(head)
            yield
        finally:
            with self._lock:
                for fk, mine in claims:
                    q = self._key_queues.get(fk)
                    if q is not None:
                        with contextlib.suppress(ValueError):
                            q.remove(mine)
                        if not q:
                            del self._key_queues[fk]
            for _fk, mine in claims:
                if not mine.done():
                    mine.set_result(None)

    @contextlib.asynccontextmanager
    async def flush_guard(self, prefix: str | None) -> AsyncGenerator[None]:
        flush_fut: Future[None] = Future()
        entry = (prefix, flush_fut)
        with self._lock:
            self._reset_if_forked_locked()
            self._flushes.append(entry)
            self._bump_prefix_locked(prefix)
            wait_futures = [
                fut
                for fk, q in self._key_queues.items()
                if prefix is None or fk.startswith(prefix)
                for fut in q
            ]
        try:
            if wait_futures:
                await asyncio.gather(*(await_cross_loop_future(f) for f in wait_futures))
            yield
        finally:
            with self._lock:
                self._bump_prefix_locked(prefix)
                with contextlib.suppress(ValueError):
                    self._flushes.remove(entry)
            if not flush_fut.done():
                flush_fut.set_result(None)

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
) -> tuple[dict[int, tuple[object, ...]], dict[int, InvalidationTracker], dict[int, Any]]:
    from simple_module_core.cache._failover_link import FailoverMemberStore

    ns_by_id = {id(s): ("sm_cache", id(s)) for s in stores.values()}
    links: dict[int, set[object]] = {sid: {ns} for sid, ns in ns_by_id.items()}
    trackers: dict[int, InvalidationTracker] = {
        id(s): InvalidationTracker() for s in stores.values()
    }
    parents_by_member: dict[int, list[Any]] = {}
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
                parents = parents_by_member.setdefault(id(member), [])
                if store not in parents:
                    parents.append(store)
    synced = {
        sid: FailoverMemberStore(next(s for s in stores.values() if id(s) == sid), parents)
        for sid, parents in parents_by_member.items()
    }
    return {sid: tuple(targets) for sid, targets in links.items()}, trackers, synced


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
    "await_cross_loop_future",
    "build_store_links",
    "drain_tracked_tasks",
]
