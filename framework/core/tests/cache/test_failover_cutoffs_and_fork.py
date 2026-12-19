"""Regression tests for failover cutoffs, mixed-tenant compaction, tenant bus routing, and fork."""

from __future__ import annotations

import asyncio
import os
from concurrent.futures import Future

import pytest
from simple_module_core.cache._failover import FailoverCacheStore
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache._types import CacheUnavailableError, StoredEntry
from simple_module_core.cache.manager import CacheManager
from simple_module_core.eventing.invalidation import Invalidation, InvalidationBus
from simple_module_core.runtime.memo import request_memo_scope


class _FlakyStore(MemoryCacheStore):
    def __init__(self, fail: bool = False) -> None:
        super().__init__()
        self.fail = fail
        self.fail_flush = False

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

    async def forget_if_stale(self, key: str, before_stamp: int) -> bool:
        self._check()
        return await super().forget_if_stale(key, before_stamp)

    async def flush(self, *, prefix: str | None = None) -> int:
        if self.fail or self.fail_flush:
            raise CacheUnavailableError("flush-boom")
        return await super().flush(prefix=prefix)

    async def flush_if_stale(self, *, prefix: str | None = None, before_stamp: int) -> int:
        if self.fail or self.fail_flush:
            raise CacheUnavailableError("flush-boom")
        return await super().flush_if_stale(prefix=prefix, before_stamp=before_stamp)

    async def acquire_write_stamp(self) -> int:
        self._check()
        return await super().acquire_write_stamp()


async def test_failed_compacted_flush_replay_preserves_cutoff_for_newer_writes() -> None:
    now = 100.0
    primary = _FlakyStore(fail=False)
    secondary = _FlakyStore(fail=False)
    fo = FailoverCacheStore([primary, secondary], backoff=5.0, clock=lambda: now)
    mgr1 = CacheManager({"default": fo})
    mgr2 = CacheManager({"default": secondary})

    secondary.fail = True
    for i in range(1000):
        await mgr1.default().platform().put(f"k{i}", i, 60)
    # Trigger overflow compaction with preserved cutoffs when secondary fails mid-drain.
    now += 11.0
    await mgr1.default().platform().put("k1000", 1000, 60)
    assert fo._pending_flushes[1] == ["p:"]

    # First recovery attempt fails on flush_if_stale, must keep cutoff intact.
    primary.fail = True
    secondary.fail = False
    secondary.fail_flush = True
    now += 25.0
    with pytest.raises(CacheUnavailableError):
        await mgr1.default().platform().get("k1")

    secondary.fail_flush = False
    await mgr2.default().platform().put("fresh", "newer", 60)
    assert await mgr1.default().platform().get("fresh") == "newer"


@pytest.mark.parametrize("global_flush", [False, True])
async def test_explicit_scoped_and_global_flush_replay_preserves_post_flush_writes(
    global_flush: bool,
) -> None:
    now = 100.0
    s0 = _FlakyStore(fail=False)
    s1 = _FlakyStore(fail=False)
    fo = FailoverCacheStore([s0, s1], backoff=5.0, clock=lambda: now)
    mgr1 = CacheManager({"default": fo}, prefix="app")
    mgr2 = CacheManager({"default": s1}, prefix="app")

    await mgr2.default().platform().put("pre", "gone", 60)
    s1.fail_flush = True
    await (mgr1.flush_all() if global_flush else mgr1.default().platform().flush())

    s1.fail_flush = False
    await mgr2.default().platform().put("post", "kept", 60)
    s0.fail = True
    now += 6.0
    assert await mgr1.default().platform().get("pre") is None
    assert await mgr1.default().platform().get("post") == "kept"


async def test_mixed_tenant_compaction_keeps_independent_scope_cutoffs() -> None:
    now = 100.0
    primary = _FlakyStore(fail=False)
    secondary = _FlakyStore(fail=False)
    fo = FailoverCacheStore([primary, secondary], backoff=5.0, clock=lambda: now)
    mgr1_a = CacheManager({"default": fo}, prefix="appA")
    mgr1_b = CacheManager({"default": fo}, prefix="appB")
    mgr2_a = CacheManager({"default": secondary}, prefix="appA")

    await mgr1_a.for_tenant("t1").put("k1", "v1", 60)
    await mgr2_a.for_tenant("t1").put("k1", "t1-newer", 60)

    # Trigger compaction exclusively via tenant t2 & appB writes while secondary is unavailable.
    secondary.fail = True
    for i in range(600):
        await mgr1_a.for_tenant("t2").put(f"b{i}", i, 60)
        await mgr1_b.for_tenant("t9").put(f"c{i}", i, 60)

    primary.fail = True
    secondary.fail = False
    now += 25.0
    assert await mgr1_a.for_tenant("t1").get("k1") == "t1-newer"


async def test_pinned_tenant_invalidation_ignores_other_tenants() -> None:
    mgr = CacheManager.in_memory()
    bus = InvalidationBus()
    repo_a = mgr.for_tenant("tA").memo()
    repo_b = mgr.for_tenant("tB").memo()

    repo_a.bind_invalidation(bus, "ch")
    repo_b.bind_invalidation(bus, "ch")

    with request_memo_scope():
        await repo_a.put("item", "val-a", 60)
        await repo_b.put("item", "val-b", 60)
        assert await repo_a.get("item") == "val-a"

        # Tenant B global flush & key delete (local & wire) must leave Tenant A untouched.
        await bus.publish("ch", key=None, tenant_id="tB")
        await bus.deliver(
            Invalidation("ch", "item", "remote-origin", "m1", tenant_id="tB").to_wire()
        )
        assert await repo_a.get("item") == "val-a"
        assert await repo_b.get("item") is None

        # Tenant A wire-delivered scoped flush invalidates Tenant A only.
        await bus.deliver(Invalidation("ch", None, "remote-origin", "m2", tenant_id="tA").to_wire())
        assert await repo_a.get("item") is None

        # Legacy None-tenant invalidation (no tenant_fn) still clears pinned repo.
        await repo_a.put("item", "val-a2", 60)
        await bus.publish("ch", key="item", tenant_id=None)
        assert await repo_a.get("item") is None


def test_fork_during_active_failover_replay_does_not_deadlock_child() -> None:
    if not hasattr(os, "fork"):
        pytest.skip("os.fork not available")

    primary = _FlakyStore(fail=True)
    secondary = MemoryCacheStore()
    asyncio.run(secondary.put_entry("p:stale", '"old"', 60))
    fo = FailoverCacheStore([primary, secondary])

    # Simulate an active replay holding _state_lock and an unfinished owner Future across fork.
    stamp = asyncio.run(secondary.acquire_write_stamp())
    assert fo._state_lock.acquire(timeout=1.0)
    fo._active_replays[1] = Future()
    fo._in_flight_items[1] = ([], [("p:stale", (stamp, False))])

    pid = os.fork()
    if pid == 0:
        try:
            res = asyncio.run(asyncio.wait_for(fo.get_entry("p:stale"), timeout=2.0))
            assert res is None
            os._exit(0)
        except BaseException:
            os._exit(1)
    else:
        fo._active_replays[1] = None
        fo._in_flight_items[1] = None
        fo._state_lock.release()
        _, status = os.waitpid(pid, 0)
        assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0


@pytest.mark.parametrize("compacted", [False, True])
async def test_global_flush_then_scoped_flush_preserves_other_tenant_newer_write(
    compacted: bool,
) -> None:
    now = 100.0
    s0, s1 = _FlakyStore(fail=False), _FlakyStore(fail=False)
    fo = FailoverCacheStore([s0, s1], backoff=5.0, clock=lambda: now)
    mgr1 = CacheManager({"default": fo}, prefix="app")
    mgr2 = CacheManager({"default": s1}, prefix="app")

    await mgr2.for_tenant("tB").put("item", "old-b", 60)
    s1.fail_flush = True
    await mgr1.flush_all()

    s1.fail_flush = False
    await mgr2.for_tenant("tB").put("item", "fresh-b", 60)

    if compacted:
        s1.fail = True
        for i in range(1001):
            await mgr1.for_tenant("tA").put(f"k{i}", i, 60)
        s1.fail = False
    else:
        s1.fail_flush = True
        await mgr1.for_tenant("tA").flush()
        s1.fail_flush = False

    s0.fail = True
    now += 25.0
    assert await mgr1.for_tenant("tB").get("item") == "fresh-b"


async def test_backoff_key_and_scoped_invalidations_preserve_independent_writes(tmp_path) -> None:
    from simple_module_db.engine.cache import CacheRow, DbCacheStore
    from sqlalchemy.ext.asyncio import create_async_engine

    now = 100.0
    p1 = _FlakyStore(fail=False)
    eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'cache.db'}")
    try:
        async with eng.begin() as conn:
            await conn.run_sync(lambda sync: CacheRow.__table__.create(sync, checkfirst=True))
        sec = DbCacheStore(eng, prune_interval=None)
        await sec.put_entry("a:app:p:k1", '"stale-k1"', 60)
        await sec.put_entry("a:app:t:t1:old", '"stale-t1"', 60)
        fo = FailoverCacheStore([p1, sec], backoff=10.0, clock=lambda: now)
        mgr1 = CacheManager({"default": fo}, prefix="app")
        mgr2 = CacheManager({"default": sec}, prefix="app")

        orig_acq = sec.acquire_write_stamp
        orig_forget = sec.forget
        orig_flush = sec.flush

        async def _down(*_a, **_kw):
            raise CacheUnavailableError("sec down")

        sec.acquire_write_stamp = _down  # type: ignore[method-assign]
        sec.forget = _down  # type: ignore[method-assign]
        sec.flush = _down  # type: ignore[method-assign]
        await mgr1.platform().forget("k1")
        await mgr1.for_tenant("t1").flush()
        sec.acquire_write_stamp = orig_acq  # type: ignore[method-assign]
        sec.forget = orig_forget  # type: ignore[method-assign]
        sec.flush = orig_flush  # type: ignore[method-assign]

        await mgr2.platform().put("k1", "fresh-k1", 60)
        await mgr2.for_tenant("t1").put("item", "fresh-t1", 60)
        p1.fail = True
        now += 15.0
        assert await mgr1.platform().get("k1") == "fresh-k1"
        assert await mgr1.for_tenant("t1").get("item") == "fresh-t1"
        assert await mgr1.for_tenant("t1").get("old") is None
    finally:
        await eng.dispose()


async def test_two_failover_managers_immediately_invalidate_reachable_secondary() -> None:
    p1, p2 = _FlakyStore(fail=False), _FlakyStore(fail=False)
    shared = MemoryCacheStore()
    await shared.put_entry("p:k", '"stale-1"', 60)
    mgr_a = CacheManager({"default": FailoverCacheStore([p1, shared])})
    mgr_b = CacheManager({"default": FailoverCacheStore([p2, shared])})

    await mgr_a.default().platform().put("k", "fresh-2", 60)
    p2.fail = True
    assert await mgr_b.default().platform().get("k") is None
