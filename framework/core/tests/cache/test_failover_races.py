"""Regression tests for named failover members, broadcast cancel, and conditional mutations."""

from __future__ import annotations

import asyncio

import pytest
from simple_module_core.cache._failover import FailoverCacheStore
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache._types import CacheUnavailableError, StoredEntry
from simple_module_core.cache.manager import CacheManager


class _FlakyStore(MemoryCacheStore):
    def __init__(self, fail: bool = True) -> None:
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

    async def add_entry(self, key: str, raw: str, ttl: float, *, stale_ttl=None) -> bool:
        self._check()
        return await super().add_entry(key, raw, ttl, stale_ttl=stale_ttl)

    async def pull_entry(self, key: str) -> StoredEntry | None:
        self._check()
        return await super().pull_entry(key)

    async def touch(self, key: str, ttl: float) -> bool:
        self._check()
        return await super().touch(key, ttl)

    async def increment(self, key: str, amount: int = 1) -> int | None:
        self._check()
        return await super().increment(key, amount)

    async def forget(self, key: str) -> bool:
        self._check()
        return await super().forget(key)

    async def forget_if_stale(self, key: str, before_stamp: int) -> bool:
        self._check()
        return await super().forget_if_stale(key, before_stamp)

    async def flush(self, *, prefix: str | None = None) -> int:
        self._check()
        return await super().flush(prefix=prefix)

    async def flush_if_stale(self, *, prefix: str | None = None, before_stamp: int) -> int:
        self._check()
        return await super().flush_if_stale(prefix=prefix, before_stamp=before_stamp)

    async def acquire_write_stamp(self) -> int:
        self._check()
        return await super().acquire_write_stamp()


async def test_named_member_writes_survive_failover_key_and_compacted_flush() -> None:
    now = 100.0
    primary = _FlakyStore(fail=False)
    secondary = _FlakyStore(fail=False)
    fo = FailoverCacheStore([primary, secondary], backoff=5.0, clock=lambda: now)
    mgr = CacheManager({"default": fo, "primary": primary, "secondary": secondary})

    # 1. Key deletion queued for secondary, superseded by direct named-repository write.
    await mgr.default().platform().put("k", "primary", 60)
    await mgr.store("secondary").platform().put("k", "newer", 60)
    primary.fail = True
    assert await mgr.default().platform().get("k") == "newer"

    # 2. Offline secondary compacted prefix flush, superseded by direct named-repo write.
    primary.fail = False
    now += 6.0
    secondary.fail = True
    for i in range(1005):
        await mgr.default().platform().put(f"c{i}", i, 60)
    assert fo._pending_flushes[1] == ["p:"]
    now += 11.0
    secondary.fail = False
    await mgr.store("secondary").platform().put("fresh", "newer2", 60)
    primary.fail = True
    assert await mgr.default().platform().get("fresh") == "newer2"


@pytest.mark.parametrize("op_name", ["forget", "flush"])
async def test_broadcast_cancellation_marks_interrupted_and_remaining_members(op_name: str) -> None:
    now = 100.0
    s0, s1, s2 = _FlakyStore(fail=False), MemoryCacheStore(), MemoryCacheStore()
    for st in (s0, s1, s2):
        await st.put_entry("p:item", '"stale"', 60)
    fo = FailoverCacheStore([s0, s1, s2], backoff=5.0, clock=lambda: now)

    entered = asyncio.Event()
    block = asyncio.Event()
    orig = s1.forget if op_name == "forget" else s1.flush

    async def gated(*args, **kwargs):
        entered.set()
        await block.wait()
        return await orig(*args, **kwargs)

    if op_name == "forget":
        s1.forget = gated  # type: ignore[method-assign]
        task = asyncio.create_task(fo.forget("p:item"))
    else:
        s1.flush = gated  # type: ignore[method-assign]
        task = asyncio.create_task(fo.flush(prefix="p:"))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    if op_name == "forget":
        s1.forget = orig  # type: ignore[method-assign]
    else:
        s1.flush = orig  # type: ignore[method-assign]

    # Once s0 fails, neither s1 nor s2 may serve invalidated data.
    s0.fail = True
    assert await fo.get_entry("p:item") is None
    fo._down_until[1] = now + 10.0
    assert await fo.get_entry("p:item") is None


async def test_failed_conditional_mutations_do_not_queue_failover_deletion() -> None:
    now = 100.0
    primary = _FlakyStore(fail=False)
    secondary = MemoryCacheStore()
    fo = FailoverCacheStore([primary, secondary], backoff=5.0, clock=lambda: now)

    await primary.put_entry("k_touch", '"keep"', 60)
    await primary.put_entry("k_add", '"keep-add"', 60)
    await primary.put_entry("k_pull", '"keep-pull"', 60)
    await primary.put_entry("k_inc", "10", 60)
    await primary.put_entry("k_zero", "10", 60)
    await secondary.put_entry("k_add", '"existing"', 60)
    await secondary.put_entry("k_zero", "1", 60)

    primary.fail = True
    assert await fo.touch("k_touch", 60) is False
    assert await fo.add_entry("k_add", '"new"', 60) is False
    assert await fo.pull_entry("k_pull") is None
    assert await fo.increment("k_inc", 1) is None
    # A counter reaching 0 IS a mutation and must invalidate primary's stale entry.
    assert await fo.increment("k_zero", -1) == 0

    primary.fail = False
    now += 6.0
    assert (await fo.get_entry("k_touch")).raw == '"keep"'  # type: ignore[union-attr]
    assert (await fo.get_entry("k_add")).raw == '"keep-add"'  # type: ignore[union-attr]
    assert (await fo.get_entry("k_pull")).raw == '"keep-pull"'  # type: ignore[union-attr]
    assert (await fo.get_entry("k_inc")).raw == "10"  # type: ignore[union-attr]
    assert await fo.get_entry("k_zero") is None


async def test_two_managers_version_aware_replay_preserves_newer_writes() -> None:
    primary1 = _FlakyStore(fail=False)
    primary2 = _FlakyStore(fail=True)
    shared = MemoryCacheStore()
    await shared.put_entry("p:k", '"stale"', 60)

    mgr1 = CacheManager({"default": FailoverCacheStore([primary1, shared])})
    mgr2 = CacheManager({"default": FailoverCacheStore([primary2, shared])})

    await mgr1.default().platform().put("k", "from-p1", 60)
    await mgr2.default().platform().put("k", "newer-p2", 60)

    primary1.fail = True
    assert await mgr1.default().platform().get("k") == "newer-p2"


async def test_healthy_compaction_threshold_preserves_unrelated_named_entry_and_memo() -> None:
    from simple_module_core.runtime.memo import request_memo_scope

    primary = _FlakyStore(fail=False)
    secondary = MemoryCacheStore()
    fo = FailoverCacheStore([primary, secondary], backoff=5.0)
    mgr = CacheManager({"default": fo, "primary": primary, "secondary": secondary})

    with request_memo_scope():
        await mgr.store("secondary").platform().put("keep", "kept", 60)
        assert await mgr.store("secondary").platform().memo().get("keep") == "kept"

        for i in range(1005):
            await mgr.default().platform().put(f"k{i}", i, 60)

        assert fo._pending_flushes[1] == []
        assert await mgr.store("secondary").platform().get("keep") == "kept"
        assert await mgr.store("secondary").platform().memo().get("keep") == "kept"


@pytest.mark.parametrize("flush_mode", ["repo", "flush_app", "flush_all"])
async def test_cancelled_failover_flush_invalidates_request_memo(flush_mode: str) -> None:
    from simple_module_core.runtime.memo import request_memo_scope

    s0, s1 = _FlakyStore(fail=False), MemoryCacheStore()
    fo = FailoverCacheStore([s0, s1], backoff=5.0)
    mgr = CacheManager({"default": fo, "s0": s0, "s1": s1}, prefix="app")
    repo = mgr.platform().memo()
    await repo.put("mk", "val", 60)
    await s1.put_entry("a:app:p:mk", '"val"', 60)

    orig_flush = s1.flush
    entered = asyncio.Event()
    block = asyncio.Event()

    async def slow_flush(*, prefix: str | None = None) -> int:
        entered.set()
        await block.wait()
        return await orig_flush(prefix=prefix)

    s1.flush = slow_flush  # type: ignore[method-assign]
    with request_memo_scope():
        assert await repo.get("mk") == "val"
        coro = (
            repo.flush()
            if flush_mode == "repo"
            else (mgr.flush_app() if flush_mode == "flush_app" else mgr.flush_all())
        )
        task = asyncio.create_task(coro)
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        s1.flush = orig_flush  # type: ignore[method-assign]
        assert await mgr.platform().get("mk") is None
        assert await repo.get("mk") is None
