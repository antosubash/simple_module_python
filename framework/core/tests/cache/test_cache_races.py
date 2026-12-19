"""Concurrency regression tests for ``put_many``, ``flush``, and unstarted SWR cancellation."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache.manager import CacheManager


async def test_put_many_and_flush_beat_suspended_remember_writes() -> None:
    store = MemoryCacheStore()
    mgr = CacheManager({"default": store})
    repo = mgr.platform()

    put_entered = asyncio.Event()
    release_put = asyncio.Event()
    orig_put = store.put_entry
    target_suffix = ":k1"

    async def gated_put(key: str, raw: str, ttl: float, *, stale_ttl=None) -> None:
        if key.endswith(target_suffix) and raw == '"old"':
            put_entered.set()
            await release_put.wait()
        await orig_put(key, raw, ttl, stale_ttl=stale_ttl)

    store.put_entry = gated_put  # type: ignore[method-assign]

    # 1. put_many waits on publish_many_guard and overwrites/invalidates the stale fill.
    fill = asyncio.create_task(repo.remember("k1", 60, lambda: "old"))
    await put_entered.wait()
    bulk = asyncio.create_task(repo.put_many({"k1": "bulk"}, 60))
    await asyncio.sleep(0)
    release_put.set()
    await asyncio.gather(fill, bulk)
    assert await repo.get("k1") == "bulk"

    # 2. Scoped flush waits for in-flight publish_guard and removes the key.
    put_entered.clear()
    release_put.clear()
    target_suffix = ":k2"
    fill2 = asyncio.create_task(repo.remember("k2", 60, lambda: "old"))
    await put_entered.wait()
    flushed = asyncio.create_task(repo.flush())
    await asyncio.sleep(0)
    release_put.set()
    await asyncio.gather(fill2, flushed)
    assert await repo.get("k2") is None


async def test_unstarted_swr_cancellation_releases_epoch_and_inflight() -> None:
    store = MemoryCacheStore()
    mgr = CacheManager({"default": store})
    repo = mgr.platform()
    await store.put_entry("p:swr", '"v1"', ttl=10, stale_ttl=30)
    store._entries["p:swr"] = store._entries["p:swr"].__class__(
        raw='"v1"',
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
        stale_until=datetime.now(UTC) + timedelta(seconds=20),
    )

    assert await repo.flexible("swr", 10, 30, lambda: "v2") == "v1"
    await mgr.drain_background(cancel=True)

    assert repo._runtime.tracker._active == {}
    _, inflight = repo._runtime.coordination()
    assert inflight == set()

    assert await repo.flexible("swr", 10, 30, lambda: "v3") == "v1"
    await mgr.drain_background()
    assert await repo.get("swr") == "v3"


async def test_put_many_and_flush_do_not_deadlock() -> None:
    store = MemoryCacheStore()
    mgr = CacheManager({"default": store})
    repo = mgr.platform()

    gate = asyncio.Event()
    started = asyncio.Event()
    orig_put = store.put_entry

    async def slow_a(key: str, raw: str, ttl: float, *, stale_ttl=None) -> None:
        if key == "p:a":
            started.set()
            await gate.wait()
        await orig_put(key, raw, ttl, stale_ttl=stale_ttl)

    store.put_entry = slow_a  # type: ignore[method-assign]
    t_a = asyncio.create_task(repo.put("a", 1, 60))
    await started.wait()
    t_many = asyncio.create_task(repo.put_many({"a": 2, "b": 3}, 60))
    await asyncio.sleep(0)
    t_flush = asyncio.create_task(repo.flush())
    await asyncio.sleep(0)
    gate.set()
    await asyncio.wait_for(asyncio.gather(t_a, t_many, t_flush), timeout=2.0)
