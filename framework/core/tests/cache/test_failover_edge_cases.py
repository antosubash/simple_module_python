"""Regression tests for cancellation, local backoff, same-scope compaction, and fork transfer."""

from __future__ import annotations

import asyncio
import os
import signal
import threading

import pytest
from simple_module_core.cache._failover import FailoverCacheStore
from simple_module_core.cache._failover_replay import run_serialized_replay
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache._types import CacheUnavailableError, StoredEntry
from simple_module_core.cache.manager import CacheManager

pytestmark = pytest.mark.filterwarnings("ignore:.*multi-threaded.*fork:DeprecationWarning")


class _FlakyStore(MemoryCacheStore):
    def __init__(self, fail: bool = False) -> None:
        super().__init__()
        self.fail = fail

    def _check(self) -> None:
        if self.fail:
            raise CacheUnavailableError("boom")

    async def get_entry(self, key: str) -> StoredEntry | None:
        self._check()
        return await super().get_entry(key)

    async def put_entry(self, key: str, raw: str, ttl: float, *, stale_ttl=None) -> None:
        self._check()
        await super().put_entry(key, raw, ttl, stale_ttl=stale_ttl)

    async def forget_if_stale(self, key: str, before_stamp: int) -> bool:
        self._check()
        return await super().forget_if_stale(key, before_stamp)

    async def flush_if_stale(self, *, prefix: str | None = None, before_stamp: int) -> int:
        self._check()
        return await super().flush_if_stale(prefix=prefix, before_stamp=before_stamp)

    async def acquire_write_stamp(self) -> int:
        self._check()
        return await super().acquire_write_stamp()


async def test_cancellation_during_immediate_propagation_queues_invalidation() -> None:
    p1 = _FlakyStore(fail=False)
    sec = MemoryCacheStore()
    await sec.put_entry("p:k", '"1"', 60)
    fo = FailoverCacheStore([p1, sec])

    async def _cancel(_key: str, _stamp: int) -> bool:
        raise asyncio.CancelledError

    orig = sec.forget_if_stale
    sec.forget_if_stale = _cancel  # type: ignore[method-assign]
    with pytest.raises(asyncio.CancelledError):
        await fo.put_entry("p:k", '"2"', 60)
    sec.forget_if_stale = orig  # type: ignore[method-assign]

    p1.fail = True
    assert await fo.get_entry("p:k") is None


async def test_recovered_secondary_is_invalidated_even_during_local_read_backoff() -> None:
    now = 100.0
    p1, p2 = _FlakyStore(fail=False), _FlakyStore(fail=False)
    shared = _FlakyStore(fail=False)
    await shared.put_entry("p:k", '"1"', 60)

    fo_a = FailoverCacheStore([p1, shared], backoff=30.0, clock=lambda: now)
    fo_b = FailoverCacheStore([p2, shared], backoff=30.0, clock=lambda: now)
    mgr_a = CacheManager({"default": fo_a})
    mgr_b = CacheManager({"default": fo_b})

    # Fail shared once during an unrelated write to enter fo_a's read backoff, then recover.
    shared.fail = True
    await mgr_a.default().platform().put("other", "x", 60)
    shared.fail = False

    # Even within fo_a's 30s backoff, k=2 invalidates shared immediately so mgr_b never reads "1".
    await mgr_a.default().platform().put("k", "2", 60)
    p2.fail = True
    assert await mgr_b.default().platform().get("k") is None


async def test_same_scope_compaction_preserves_independent_write_and_quarantines_stale() -> None:
    now = 100.0
    p1 = _FlakyStore(fail=False)
    sec = _FlakyStore(fail=False)
    await sec.put_entry("t:A:k500", '"stale-500"', 60)
    fo = FailoverCacheStore([p1, sec], backoff=5.0, clock=lambda: now)
    mgr1 = CacheManager({"default": fo})
    mgr2 = CacheManager({"default": sec})

    sec.fail = True
    await mgr1.for_tenant("A").forget("k")
    sec.fail = False
    await mgr2.for_tenant("A").put("k", "fresh", 60)

    sec.fail = True
    for i in range(1001):
        await mgr1.for_tenant("A").forget(f"k{i}")

    p1.fail = True
    sec.fail = False
    now += 6.0
    # Independent write newer than its own key invalidation survives compaction on sec!
    assert await mgr2.for_tenant("A").get("k") == "fresh"
    # Pre-compaction stale entries stay quarantined from failover reads!
    assert await mgr1.for_tenant("A").get("k500") is None


def test_fork_during_interrupted_snapshot_transfer_preserves_work() -> None:
    if not hasattr(os, "fork"):
        pytest.skip("os.fork not available")

    p1 = _FlakyStore(fail=True)
    sec = MemoryCacheStore()
    asyncio.run(sec.put_entry("p:stale", '"old"', 60))
    fo = FailoverCacheStore([p1, sec])

    stamp = asyncio.run(sec.acquire_write_stamp())
    entered = threading.Event()
    release = threading.Event()

    parent_pid = os.getpid()

    class _PauseOnClear(dict):
        def clear(self) -> None:
            if os.getpid() == parent_pid:
                entered.set()
                release.wait(timeout=5.0)
            super().clear()

    fo._pending_forgets[1] = _PauseOnClear({"p:stale": (stamp, False)})
    t = threading.Thread(
        target=lambda: asyncio.run(
            run_serialized_replay(
                sec,
                fo._pending_flushes[1],
                fo._flush_cutoffs[1],
                fo._pending_forgets[1],
                fo._active_replays,
                fo._in_flight_items,
                1,
                fo._state_lock,
                quarantine=fo._quarantine,
            )
        ),
        daemon=True,
    )
    t.start()
    assert entered.wait(timeout=2.0)

    pid = os.fork()
    if pid == 0:
        signal.alarm(3)
        try:
            assert asyncio.run(fo.get_entry("p:stale")) is None
            os._exit(0)
        except BaseException:
            os._exit(1)
    release.set()
    t.join(timeout=2.0)
    _, status = os.waitpid(pid, 0)
    assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0
