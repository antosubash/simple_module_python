"""Cross-loop synchronization primitives and fork-reset registration helpers."""

from __future__ import annotations

import asyncio
import contextlib
import os
import threading
import weakref
from collections import deque
from collections.abc import AsyncGenerator
from concurrent.futures import Future
from typing import Any

_FORK_RESETTABLES: set[weakref.ref[Any]] = set()


def register_fork_reset(obj: Any) -> None:
    """Register an object whose ``_reset_forked()`` must run immediately after ``os.fork()``."""
    _FORK_RESETTABLES.add(weakref.ref(obj, _FORK_RESETTABLES.discard))


def _run_fork_resets() -> None:
    for ref in tuple(_FORK_RESETTABLES):
        obj = ref()
        if obj is not None:
            obj._reset_forked()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_run_fork_resets)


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


class CrossLoopLock:
    """Thread-safe async mutex usable across multiple event loops via FIFO futures."""

    def __init__(self) -> None:
        self._pid = os.getpid()
        self._lock = threading.Lock()
        self._queue: deque[Future[None]] = deque()
        register_fork_reset(self)

    def _reset_forked(self) -> None:
        self._pid = os.getpid()
        self._lock = threading.Lock()
        self._queue = deque()

    def _ensure_pid(self) -> None:
        if os.getpid() != self._pid:
            self._reset_forked()

    @contextlib.asynccontextmanager
    async def acquire(self) -> AsyncGenerator[None]:
        self._ensure_pid()
        mine: Future[None] = Future()
        with self._lock:
            self._queue.append(mine)
        try:
            while True:
                self._ensure_pid()
                with self._lock:
                    if self._queue[0] is mine:
                        break
                    head = self._queue[0]
                await await_cross_loop_future(head)
            yield
        finally:
            self._ensure_pid()
            with self._lock, contextlib.suppress(ValueError):
                self._queue.remove(mine)
            if not mine.done():
                mine.set_result(None)


__all__ = ["CrossLoopLock", "await_cross_loop_future", "register_fork_reset"]
