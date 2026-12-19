"""Tests for SWR ``flexible()``, request ``memo()``, and ``CacheManager`` lifecycle."""

from __future__ import annotations

import asyncio
import threading

import pytest
from simple_module_core.cache._failover import FailoverCacheStore
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache._types import CacheDecodeError
from simple_module_core.cache.manager import (
    CacheManager,
    _add_cache_listener,
    _remove_cache_listener,
    configure_cache,
)
from simple_module_core.runtime.context import execution_context, sm_context
from simple_module_core.runtime.memo import (
    in_request_memo_scope,
    request_memo_scope,
    suspend_request_memo_scope,
)
from simple_module_db.scoping.tenancy import tenant_context


async def test_flexible_swr_lifecycle_detached_context_and_suspended_memo(clock, caplog) -> None:
    clock.freeze("2026-06-01T12:00:00+00:00")
    manager = CacheManager.in_memory()
    repo = manager.default()

    with pytest.raises(ValueError):
        await repo.flexible("bad", fresh=10, grace=10, factory=lambda: "x")

    with tenant_context("t1"):
        assert await repo.flexible("k", 10, 30, lambda: "v1") == "v1"
        clock.advance(seconds=5)
        assert await repo.flexible("k", 10, 30, lambda: "should-not-run") == "v1"

    observed: dict[str, object] = {}
    gate = asyncio.Event()
    calls = 0

    async def refresh() -> str:
        nonlocal calls
        calls += 1
        observed["tenant"] = sm_context.tenant_id
        observed["secret"] = sm_context.get_hidden("req_secret")
        observed["in_memo"] = in_request_memo_scope()
        await asyncio.wait_for(gate.wait(), timeout=5.0)
        return "v2"

    clock.advance(seconds=10)  # t=15: stale (10 <= 15 < 30)
    with (
        request_memo_scope(),
        tenant_context("t1"),
        execution_context(hidden={"req_secret": "leak"}),
    ):
        assert await repo.flexible("k", 10, 30, refresh) == "v1"
        assert await repo.flexible("k", 10, 30, refresh) == "v1"
        gate.set()
        await manager.drain_background()

    assert calls == 1
    assert observed == {"tenant": "t1", "secret": None, "in_memo": False}
    with tenant_context("t1"):
        assert await repo.get("k") == "v2"

        # Failed background refresh logs a warning without breaking the caller.
        clock.advance(seconds=15)
        with caplog.at_level("WARNING"):
            stale_val = await repo.flexible(
                "k", 10, 30, lambda: (_ for _ in ()).throw(RuntimeError("swr boom"))
            )
            await manager.drain_background()
        assert stale_val == "v2"
        assert "Cache SWR refresh failed" in caplog.text

        # Past grace window recomputes inline.
        clock.advance(seconds=40)
        assert await repo.flexible("k", 10, 30, lambda: "v3") == "v3"


async def test_memo_shares_reads_invalidates_across_handles_and_suspends() -> None:
    store = MemoryCacheStore()
    reads = 0
    orig_get = store.get_entry

    async def counted_get(key: str):
        nonlocal reads
        reads += 1
        return await orig_get(key)

    store.get_entry = counted_get  # type: ignore[method-assign]
    manager = CacheManager({"default": store})
    plain = manager.default()
    memo = plain.memo()

    await plain.put("x", "one", 60)
    with request_memo_scope():
        assert await memo.get("x") == "one"
        assert await memo.get("x") == "one"
        assert reads == 1

        # Suspension bypasses the memo dict without discarding it.
        with suspend_request_memo_scope():
            assert await memo.get("x") == "one"
        assert reads == 2

        # Write through the non-memo handle invalidates the memo entry immediately.
        await plain.put("x", "two", 60)
        assert await memo.get("x") == "two"
        assert reads == 3

        await plain.flush()
        assert await memo.get("x") is None

    # Outside a scope, memo() never caches across calls.
    await plain.put("y", "fresh", 60)
    before = reads
    assert await memo.get("y") == "fresh"
    assert await memo.get("y") == "fresh"
    assert reads == before + 2


async def test_cache_manager_listeners_and_aclose() -> None:
    seen: list[CacheManager] = []
    _add_cache_listener(seen.append)
    try:
        mgr = CacheManager.in_memory()
        configure_cache(mgr)
        assert seen == [mgr]
        with pytest.raises(KeyError):
            mgr.store("nope")
        await mgr.aclose()
    finally:
        _remove_cache_listener(seen.append)
        configure_cache(None)


async def test_memo_remember_coalesces_epoch_invalidations_and_failover_aliases() -> None:
    store = MemoryCacheStore()
    mgr = CacheManager({"default": store})
    memo = mgr.default().memo()
    gate = asyncio.Event()
    calls = 0

    async def load() -> int:
        nonlocal calls
        calls += 1
        await gate.wait()
        return calls

    async def req(idx: int) -> int:
        with request_memo_scope():
            return await memo.remember("k", 60, load)

    t1 = asyncio.create_task(req(1))
    t2 = asyncio.create_task(req(2))
    await asyncio.sleep(0)
    gate.set()
    assert sorted(await asyncio.gather(t1, t2)) == [1, 1]
    assert calls == 1

    # Invalidation during an in-flight factory prevents storing stale data.
    fill_started = asyncio.Event()
    release_fill = asyncio.Event()
    source_val = "stale"

    async def read_source() -> str:
        fill_started.set()
        await release_fill.wait()
        return source_val

    task = asyncio.create_task(mgr.default().remember("race", 60, read_source))
    await fill_started.wait()
    source_val = "fresh"
    await mgr.default().forget("race")
    release_fill.set()
    assert await task == "fresh"
    assert await mgr.default().get("race") == "fresh"

    # Invalid as_type factory output raises without caching; failover aliases share
    # memo + single close.
    with pytest.raises(CacheDecodeError):
        await mgr.default().remember("typed", 60, lambda: "bad", as_type=int)
    assert await mgr.default().has("typed") is False

    closes = 0

    class _CountingStore(MemoryCacheStore):
        async def aclose(self) -> None:
            nonlocal closes
            closes += 1

    member = _CountingStore()
    fo = FailoverCacheStore([member], owns_stores=False)
    fo_mgr = CacheManager({"memory": member, "default": fo})
    with request_memo_scope():
        await fo_mgr.default().put("alias", 1, 60)
        assert await fo_mgr.default().memo().get("alias") == 1
        await fo_mgr.store("memory").put("alias", 2, 60)
        assert await fo_mgr.default().memo().get("alias") == 2
    await fo_mgr.aclose()
    assert closes == 1


def test_manager_cross_loop_singleflight_and_drain() -> None:
    mgr = CacheManager.in_memory()
    results: list[str] = []

    def worker(val: str) -> None:
        async def _run() -> None:
            results.append(await mgr.default().remember(f"k:{val}", 60, lambda: val))
            await mgr.drain_background()

        asyncio.run(_run())

    threads = [threading.Thread(target=worker, args=(str(i),)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)
    assert sorted(results) == ["0", "1"]
    asyncio.run(mgr.aclose())
