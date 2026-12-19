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


def test_cross_loop_publish_guard_coordinates_with_put_many_forget_and_flush() -> None:
    import threading

    store = MemoryCacheStore()
    mgr = CacheManager({"default": store})
    orig_put = store.put_entry

    for label, second_op in (
        ("k1", lambda r: r.put_many({"k1": "bulk"}, 60)),
        ("k2", lambda r: r.forget("k2")),
        ("k3", lambda r: r.flush()),
    ):
        entered = threading.Event()
        release = threading.Event()

        async def gated_put(
            key: str,
            raw: str,
            ttl: float,
            *,
            stale_ttl=None,
            _lbl=label,
            _ent=entered,
            _rel=release,
        ) -> None:
            if key.endswith(f":{_lbl}") and raw == '"old"':
                _ent.set()
                await asyncio.to_thread(_rel.wait, 2.0)
            await orig_put(key, raw, ttl, stale_ttl=stale_ttl)

        store.put_entry = gated_put  # type: ignore[method-assign]
        t1 = threading.Thread(
            target=lambda _lbl=label: asyncio.run(mgr.platform().remember(_lbl, 60, lambda: "old"))
        )
        t1.start()
        assert entered.wait(timeout=2.0)

        done_second = threading.Event()

        def run_second(_op=second_op, _done=done_second) -> None:
            asyncio.run(_op(mgr.platform()))
            _done.set()

        t2 = threading.Thread(target=run_second)
        t2.start()
        assert not done_second.wait(timeout=0.05)
        release.set()
        t1.join(timeout=2.0)
        t2.join(timeout=2.0)
        assert not t1.is_alive() and not t2.is_alive()

        async def _check(_lbl=label) -> None:
            if _lbl == "k1":
                assert await mgr.platform().get("k1") == "bulk"
            else:
                assert await mgr.platform().get(_lbl) is None

        asyncio.run(_check())

    async def verify() -> None:
        tracker = mgr.platform()._runtime.tracker
        assert not tracker._key_queues
        assert not tracker._flushes
        assert not tracker._active

    asyncio.run(verify())


def test_loop_coordination_weakly_releases_closed_event_loops() -> None:
    import gc

    from simple_module_core.cache.manager import CacheManager

    mgr = CacheManager.in_memory()

    async def touch_loop() -> None:
        mgr._coordination_for("default")

    asyncio.run(touch_loop())
    gc.collect()
    assert len(mgr._coord._loops) == 0
