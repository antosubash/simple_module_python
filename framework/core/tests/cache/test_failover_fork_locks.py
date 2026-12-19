"""Regression tests verifying ``os.fork()`` succeeds while threads hold cache locks."""

from __future__ import annotations

import asyncio
import concurrent.futures
import os
import select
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
    if hasattr(os, "pidfd_open"):
        pidfd = os.pidfd_open(pid)
        try:
            ready, _, _ = select.select([pidfd], [], [], 3.0)
        finally:
            os.close(pidfd)
        if not ready:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
            pytest.fail("Forked child deadlocked holding parent lock")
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


def test_fork_while_parent_holds_member_lock_and_restores_in_flight_replay() -> None:
    if not hasattr(os, "fork"):
        pytest.skip("os.fork not available")

    class _StampedLockedStore:
        def __init__(self) -> None:
            self._inner = MemoryCacheStore()
            self._state_lock = threading.Lock()

        def _reset_forked(self) -> None:
            self._state_lock = threading.Lock()

        def is_stamp_after_or_equal(self, entry_stamp: int | None, watermark: int) -> bool:
            with self._state_lock:
                return entry_stamp is not None and entry_stamp >= watermark

        def __getattr__(self, name: str):
            return getattr(self._inner, name)

    member = _StampedLockedStore()
    sec = MemoryCacheStore()
    fo = FailoverCacheStore([member, sec])
    fo._in_flight_items[0] = ([], [("p:k", (10, False))])
    fo._pending_forgets[0]["p:k"] = (12, False)

    def _child() -> None:
        async def _work() -> None:
            assert await member.put_entry("p:k", '"stale"', 60) is None
            assert await fo.get_entry("p:k") is None

        asyncio.run(_work())

    _run_fork_with_held_lock(member._state_lock, _child)


def test_quarantine_concurrent_reads_and_mutations_no_keyerror() -> None:
    prim = MemoryCacheStore()
    sec = MemoryCacheStore()
    fo = FailoverCacheStore([prim, sec])
    fo._quarantine.mark_key(0, prim, "t:1:k", 1, cap=1000)
    asyncio.run(prim.put_entry("t:1:k", '"fresh"', 60))

    in_check = threading.Event()
    allow_first = threading.Event()
    t2_ready = threading.Event()
    t2_interleaved = threading.Event()
    gate_lock = threading.Lock()
    first_claimed = False
    orig_get = prim.get_entry

    async def tracked_get(key: str):
        nonlocal first_claimed
        claim_first = False
        with gate_lock:
            if not first_claimed:
                first_claimed = True
                claim_first = True
        if not claim_first:
            t2_ready.set()
        return await orig_get(key)

    def _check(entry_stamp: int | None, watermark: int) -> bool:
        if not in_check.is_set():
            in_check.set()
            allow_first.wait(timeout=5.0)
        elif not allow_first.is_set():
            t2_interleaved.set()
        return True

    prim.get_entry = tracked_get  # type: ignore[method-assign]
    prim.is_stamp_after_or_equal = _check  # type: ignore[attr-defined]
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(asyncio.run, fo.get_entry("t:1:k"))
        assert in_check.wait(timeout=2.0)
        f2 = pool.submit(asyncio.run, fo.get_entry("t:1:k"))
        assert t2_ready.wait(timeout=2.0)
        assert not t2_interleaved.wait(timeout=0.05)
        allow_first.set()
        for fut in (f1, f2):
            entry = fut.result(timeout=5.0)
            assert entry is not None and entry.raw == '"fresh"'
