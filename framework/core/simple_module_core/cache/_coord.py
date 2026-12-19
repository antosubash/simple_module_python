"""Cross-loop coordination, invalidation epoch tracking, and background task draining."""

from __future__ import annotations

import asyncio
import contextlib
import os
import threading
import weakref
from collections import deque
from collections.abc import AsyncGenerator, Callable, Sequence
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from simple_module_core.cache._coord_locks import (
    CrossLoopLock,
    await_cross_loop_future,
    register_fork_reset,
)

if TYPE_CHECKING:
    from simple_module_core.runtime.singleflight import SingleFlight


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
        register_fork_reset(self)

    def _reset_forked(self) -> None:
        self._pid = os.getpid()
        self._lock = threading.Lock()
        self._active = {}
        self._key_queues = {}
        self._flushes = []

    def _ensure_pid(self) -> None:
        if os.getpid() != self._pid:
            self._reset_forked()

    def begin(self, full_key: str) -> int:
        self._ensure_pid()
        with self._lock:
            slot = self._active.get(full_key)
            if slot is None:
                slot = _ActiveFill(epoch=0, waiters=0)
                self._active[full_key] = slot
            slot.waiters += 1
            return slot.epoch

    def end(self, full_key: str) -> None:
        self._ensure_pid()
        with self._lock:
            slot = self._active.get(full_key)
            if slot is None:
                return
            slot.waiters -= 1
            if slot.waiters <= 0:
                del self._active[full_key]

    def is_valid(self, full_key: str, started_epoch: int) -> bool:
        self._ensure_pid()
        with self._lock:
            slot = self._active.get(full_key)
            return slot is not None and slot.epoch == started_epoch

    def bump_key(self, full_key: str) -> None:
        self._ensure_pid()
        with self._lock:
            slot = self._active.get(full_key)
            if slot is not None:
                slot.epoch += 1

    def bump_prefix(self, prefix: str | None) -> None:
        self._ensure_pid()
        with self._lock:
            self._bump_prefix_locked(prefix)

    @contextlib.asynccontextmanager
    async def publish_guard(self, full_key: str) -> AsyncGenerator[None]:
        async with self.publish_many_guard((full_key,)):
            yield

    @contextlib.asynccontextmanager
    async def publish_many_guard(self, full_keys: Sequence[str]) -> AsyncGenerator[None]:
        self._ensure_pid()
        ordered = sorted(set(full_keys))
        if not ordered:
            yield
            return
        while True:
            self._ensure_pid()
            with self._lock:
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
                    self._ensure_pid()
                    with self._lock:
                        q = self._key_queues[fk]
                        if q[0] is mine:
                            break
                        head = q[0]
                    await await_cross_loop_future(head)
            yield
        finally:
            self._ensure_pid()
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
        self._ensure_pid()
        flush_fut: Future[None] = Future()
        entry = (prefix, flush_fut)
        with self._lock:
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
            self._ensure_pid()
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


class LoopCoordination:
    """Thread-safe per-(pid, running-loop) SingleFlight + SWR state with weak loop cleanup."""

    def __init__(self) -> None:
        self._pid = os.getpid()
        self._lock = threading.Lock()
        self._loops: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, dict[str, tuple[SingleFlight, set[str]]]
        ] = weakref.WeakKeyDictionary()
        register_fork_reset(self)

    def _reset_forked(self) -> None:
        self._pid = os.getpid()
        self._lock = threading.Lock()
        self._loops = weakref.WeakKeyDictionary()

    def get(self, target: str = "") -> tuple[SingleFlight, set[str]]:
        if os.getpid() != self._pid:
            self._reset_forked()
        loop = asyncio.get_running_loop()
        with self._lock:
            by_target = self._loops.get(loop)
            if by_target is None:
                by_target = {}
                self._loops[loop] = by_target
            pair = by_target.get(target)
            if pair is None:
                from simple_module_core.runtime.singleflight import SingleFlight

                pair = (SingleFlight(), set())
                by_target[target] = pair
            return pair


@dataclass
class RepoRuntime:
    """Shared coordination, invalidation epoch, and memo wiring across cloned repo views."""

    store: Any
    tracker: InvalidationTracker = field(default_factory=InvalidationTracker)
    task_tracker: Any = None
    memo_ns: object = field(default=None)
    memo_targets: tuple[object, ...] = field(default=())
    coord_fn: Callable[[], tuple[SingleFlight, set[str]]] | None = None
    _coord: LoopCoordination = field(default_factory=LoopCoordination)
    _local_tasks: set[asyncio.Task[Any]] = field(default_factory=set)

    def __post_init__(self) -> None:
        if self.memo_ns is None:
            self.memo_ns = ("sm_cache", id(self.store))
        if not self.memo_targets:
            self.memo_targets = (self.memo_ns,)

    def coordination(self) -> tuple[SingleFlight, set[str]]:
        return self.coord_fn() if self.coord_fn is not None else self._coord.get()

    def spawn_task(self, task: asyncio.Task[Any]) -> None:
        if self.task_tracker is not None:
            self.task_tracker(task)
            return
        self._local_tasks.add(task)
        task.add_done_callback(self._local_tasks.discard)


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
    "CrossLoopLock",
    "InvalidationTracker",
    "RepoRuntime",
    "await_cross_loop_future",
    "drain_tracked_tasks",
    "register_fork_reset",
]
