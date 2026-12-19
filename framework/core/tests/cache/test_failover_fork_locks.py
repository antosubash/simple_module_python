"""Regression tests verifying ``os.fork()`` succeeds while threads hold cache locks."""

from __future__ import annotations

import asyncio
import os
import signal
import threading

import pytest
from simple_module_core.cache._coord import CrossLoopLock, InvalidationTracker
from simple_module_core.cache._failover import FailoverCacheStore
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache.manager import CacheManager

pytestmark = pytest.mark.filterwarnings("ignore:.*multi-threaded.*fork:DeprecationWarning")


def _run_fork_with_held_lock(lock: threading.Lock | threading.RLock, child_fn) -> None:
    if not hasattr(os, "fork"):
        pytest.skip("os.fork not available")

    held = threading.Event()
    release = threading.Event()

    def _holder() -> None:
        with lock:
            held.set()
            release.wait(timeout=5.0)

    t = threading.Thread(target=_holder, daemon=True)
    t.start()
    assert held.wait(timeout=2.0)
    pid = os.fork()
    if pid == 0:
        signal.alarm(3)
        try:
            child_fn()
            os._exit(0)
        except BaseException:
            os._exit(1)
    release.set()
    t.join(timeout=2.0)
    _, status = os.waitpid(pid, 0)
    assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0


def test_fork_while_thread_holds_memory_store_lock() -> None:
    mem = MemoryCacheStore()
    mgr = CacheManager({"default": mem})

    def _child() -> None:
        async def _work() -> None:
            repo = mgr.default().platform()
            await repo.put("k", "v", 60)
            assert await repo.get("k") == "v"
            assert await repo.remember("rem", 60, lambda: "filled") == "filled"

        asyncio.run(_work())

    _run_fork_with_held_lock(mem._lock, _child)


def test_fork_while_thread_holds_invalidation_tracker_lock() -> None:
    mem = MemoryCacheStore()
    mgr = CacheManager({"default": mem})
    tracker: InvalidationTracker = mgr._store_trackers[id(mem)]

    def _child() -> None:
        async def _work() -> None:
            repo = mgr.default().platform()
            assert await repo.remember("rem", 60, lambda: "filled") == "filled"
            await repo.forget("rem")
            assert await repo.get("rem") is None

        asyncio.run(_work())

    _run_fork_with_held_lock(tracker._lock, _child)


def test_fork_while_thread_holds_cross_loop_and_failover_locks() -> None:
    cross = CrossLoopLock()
    mem_p, mem_s = MemoryCacheStore(), MemoryCacheStore()
    fo = FailoverCacheStore([mem_p, mem_s])

    def _child_cross() -> None:
        async def _work() -> None:
            async with cross.acquire():
                pass

        asyncio.run(_work())

    def _child_failover() -> None:
        async def _work() -> None:
            await fo.put_entry("p:k", '"child"', 60)
            entry = await fo.get_entry("p:k")
            assert entry is not None and entry.raw == '"child"'

        asyncio.run(_work())

    _run_fork_with_held_lock(cross._lock, _child_cross)
    _run_fork_with_held_lock(fo._state_lock, _child_failover)
