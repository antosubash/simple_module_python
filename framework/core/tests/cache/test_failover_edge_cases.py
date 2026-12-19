"""Regression tests for cancellation, local backoff, same-scope compaction, and fork transfer."""

from __future__ import annotations

import asyncio
import dataclasses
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

    async def forget(self, key: str) -> bool:
        self._check()
        return await super().forget(key)

    async def flush(self, *, prefix: str | None = None) -> int:
        self._check()
        return await super().flush(prefix=prefix)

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


async def test_repeated_uniform_compactions_preserve_inter_batch_independent_writes() -> None:
    now = 100.0
    p1 = _FlakyStore(fail=False)
    sec = _FlakyStore(fail=False)
    fo = FailoverCacheStore([p1, sec], backoff=5.0, clock=lambda: now)
    mgr1 = CacheManager({"default": fo})
    mgr2 = CacheManager({"default": sec})

    # Batch 1: uniform stamp=10 compaction; mgr2 writes fresh=15; Batch 2 at stamp=20.
    sec.fail = True
    orig_peek = sec.peek_write_stamp
    fixed = 10
    sec.peek_write_stamp = lambda: fixed  # type: ignore[method-assign]
    for i in range(1001):
        await mgr1.for_tenant("A").forget(f"b1_{i}")
    assert fo._pending_flushes[1] == ["t:A:"]
    assert fo._flush_cutoffs[1]["t:A:"] == (10, 10, False)
    sec.peek_write_stamp = orig_peek  # type: ignore[method-assign]

    sec.fail = False
    while (await sec.acquire_write_stamp()) < 14:
        pass
    await mgr2.for_tenant("A").put("b1_0", "fresh-mid", 60)

    sec.fail = True
    fixed = 20
    sec.peek_write_stamp = lambda: fixed  # type: ignore[method-assign]
    for i in range(1001):
        await mgr1.for_tenant("A").forget(f"b2_{i}")
    assert fo._flush_cutoffs[1]["t:A:"] == (10, 20, False)
    sec.peek_write_stamp = orig_peek  # type: ignore[method-assign]

    # Replay through fo first, then check mgr2 still keeps its inter-batch write.
    sec.fail = False
    p1.fail = True
    now += 6.0
    assert await mgr1.for_tenant("A").get("b1_0") is None
    assert await mgr2.for_tenant("A").get("b1_0") == "fresh-mid"


async def test_quarantined_pull_and_named_member_quarantine_and_watermark_order() -> None:
    now = 100.0
    prim = _FlakyStore(fail=False)
    sec = MemoryCacheStore()
    await prim.put_entry("p:pull_k", '"stale-pull"', 60)
    await prim.put_entry("p:named_k", '"stale-named"', 60)
    await prim.put_entry("p:cnt", "100", 60)

    # Cold-start outage + no peek stamp queues unresolved invalidations keeping raw rows on prim.
    prim.fail = True
    prim.peek_write_stamp = None  # type: ignore[assignment]
    prim.backoff_write_stamp = lambda _last, _elapsed: None  # type: ignore[method-assign, assignment]
    fo = FailoverCacheStore([prim, sec], backoff=5.0, clock=lambda: now)
    mgr = CacheManager({"default": fo, "primary": prim, "secondary": sec})
    await mgr.default().platform().forget("pull_k")
    await mgr.default().platform().forget("named_k")
    await mgr.default().platform().forget("cnt")
    assert len(fo._pending_forgets[0]) == 3

    # Secondary gets valid fallback for pull_k; prim recovers with stale rows still in place.
    await sec.put_entry("p:pull_k", '"valid-fallback"', 60)
    prim.fail = False
    del prim.peek_write_stamp
    del prim.backoff_write_stamp
    now += 6.0
    assert "p:pull_k" in prim._entries and "p:named_k" in prim._entries and "p:cnt" in prim._entries
    assert await fo.pull_entry("p:pull_k") is None
    assert (await sec.get_entry("p:pull_k")).raw == '"valid-fallback"'  # type: ignore[union-attr]

    # Named member reads & counters enforce parent quarantine while stale raw rows sit in prim.
    assert "p:named_k" in prim._entries and "p:cnt" in prim._entries
    assert await mgr.store("primary").platform().get("named_k") is None
    assert await mgr.store("primary").platform().increment_or_add("cnt", 1, ttl=60) == 1

    # Out-of-order completion must not regress _last_stamps[0].
    from simple_module_core.cache._failover_link import _record_last_stamp

    _record_last_stamp(fo, 0, prim, 50, 1000)
    _record_last_stamp(fo, 0, prim, 40, 2000)
    assert fo._last_stamps[0] == 50


async def test_destructive_pull_refresh_failure_does_not_consume_secondary() -> None:
    prim = MemoryCacheStore()
    sec = MemoryCacheStore()
    await prim.put_entry("p:k", '"old"', 60)
    await sec.put_entry("p:k", '"valid-sec"', 60)
    fo = FailoverCacheStore([prim, sec])
    fo._quarantine.mark_key(0, prim, "p:k", 10, cap=1000)

    async def boom_filter(_idx: int, _store: object, _key: str, _entry: StoredEntry | None):
        raise CacheUnavailableError("refresh down")

    fo._quarantine.filter_entry_async = boom_filter  # type: ignore[method-assign]
    assert await fo.pull_entry("p:k") is None
    assert (await sec.get_entry("p:k")).raw == '"valid-sec"'  # type: ignore[union-attr]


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
            # Pause AFTER clearing so ONLY the published snapshot preserves work across fork.
            super().clear()
            if os.getpid() == parent_pid:
                entered.set()
                release.wait(timeout=5.0)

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


async def test_filter_entry_async_revalidates_captured_watermark_across_clear_key() -> None:
    prim, sec = MemoryCacheStore(), MemoryCacheStore()
    fo = FailoverCacheStore([prim, sec])
    fo._quarantine.mark_key(0, prim, "p:k", 10, cap=1000)
    await prim.put_entry("p:k", '"stale"', 60)
    stale_entry = await prim.get_entry("p:k")
    assert stale_entry is not None
    stale_entry = dataclasses.replace(stale_entry, write_stamp=5)

    async def clear_during_refresh(_stamp: int | None) -> None:
        fo._quarantine.clear_key(0, "p:k")

    prim.refresh_epoch_for_stamp = clear_during_refresh  # type: ignore[attr-defined]
    assert await fo._quarantine.filter_entry_async(0, prim, "p:k", stale_entry) is None
