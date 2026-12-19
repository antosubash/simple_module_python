"""Fill, stale-while-revalidate, and request-memo race regression tests."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache.manager import CacheManager
from simple_module_core.runtime.memo import request_memo_scope


@pytest.mark.parametrize("mode", ["remember", "flexible"])
async def test_remember_and_flexible_recheck_invalidate_on_mid_read_put(mode: str) -> None:
    store = MemoryCacheStore()
    mgr = CacheManager({"default": store})
    repo = mgr.platform()
    orig_get = store.get_entry
    calls = 0
    suspended = asyncio.Event()
    release = asyncio.Event()

    async def slow_second_get(key: str):
        nonlocal calls
        res = await orig_get(key)
        if key.endswith(":mid"):
            calls += 1
            if calls == 2:
                suspended.set()
                await release.wait()
        return res

    store.get_entry = slow_second_get  # type: ignore[method-assign]
    task = asyncio.create_task(
        repo.remember("mid", 60, lambda: "factory")
        if mode == "remember"
        else repo.flexible("mid", 10, 30, lambda: "factory")
    )
    await suspended.wait()
    await repo.put("mid", "explicit", 60)
    release.set()
    assert await task == "explicit"
    assert await repo.get("mid") == "explicit"


async def test_stale_refresh_scheduling_skips_stale_snapshot_when_invalidated_mid_read() -> None:
    stale_store = MemoryCacheStore()
    stale_mgr = CacheManager({"default": stale_store})
    stale_repo = stale_mgr.platform()
    await stale_store.put_entry("p:stale", '"v1"', 10, stale_ttl=30)
    stale_store._entries["p:stale"] = stale_store._entries["p:stale"].__class__(
        raw='"v1"',
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
        stale_until=datetime.now(UTC) + timedelta(seconds=20),
    )
    s_orig = stale_store.get_entry
    s_entered, s_rel = asyncio.Event(), asyncio.Event()
    once = True

    async def slow_stale_get(key: str):
        nonlocal once
        res = await s_orig(key)
        if key.endswith(":stale") and once:
            once = False
            s_entered.set()
            await s_rel.wait()
        return res

    stale_store.get_entry = slow_stale_get  # type: ignore[method-assign]
    refreshes = 0

    def stale_factory() -> str:
        nonlocal refreshes
        refreshes += 1
        return "v2-stale-bg"

    ftask = asyncio.create_task(stale_repo.flexible("stale", 10, 30, stale_factory))
    await s_entered.wait()
    await stale_repo.put("stale", "v3-fresh", 60)
    s_rel.set()
    assert await ftask == "v3-fresh"
    await stale_mgr.drain_background()
    assert refreshes == 0


async def test_older_swr_refresh_does_not_overwrite_newer_inline_fill(
    clock,
) -> None:
    clock.freeze("2026-01-01T00:00:00+00:00")
    store = MemoryCacheStore()
    mgr = CacheManager({"default": store})
    repo = mgr.platform()
    await store.put_entry("p:swr", '"v1"', 10, stale_ttl=30)

    clock.advance(seconds=15)
    started = asyncio.Event()
    release = asyncio.Event()
    gen = 0

    async def refresh() -> str:
        nonlocal gen
        gen += 1
        if gen == 1:
            started.set()
            await release.wait()
            return "v2-stale-bg"
        return "v3-inline"

    assert await repo.flexible("swr", 10, 30, refresh) == "v1"
    await started.wait()
    clock.advance(seconds=25)
    assert await repo.flexible("swr", 10, 30, refresh) == "v3-inline"
    release.set()
    await mgr.drain_background()
    assert await repo.get("swr") == "v3-inline"


@pytest.mark.parametrize("action", ["forget", "flush"])
async def test_memoized_remember_recheck_does_not_resurrect_invalidated_entry(action: str) -> None:
    store = MemoryCacheStore()
    mgr = CacheManager({"default": store})
    repo = mgr.platform().memo()
    orig_get = store.get_entry
    recheck_calls = 0
    suspended = asyncio.Event()
    release = asyncio.Event()

    async def gated_recheck(key: str):
        nonlocal recheck_calls
        res = await orig_get(key)
        if key.endswith(":mk") and res is not None:
            recheck_calls += 1
            suspended.set()
            await release.wait()
        return res

    store.get_entry = gated_recheck  # type: ignore[method-assign]
    with request_memo_scope():
        assert await repo.get("mk") is None
        await store.put_entry("p:mk", '"first"', 60)
        task = asyncio.create_task(repo.remember("mk", 60, lambda: "factory", coalesce=True))
        await suspended.wait()
        if action == "forget":
            await repo.forget("mk")
        else:
            await repo.flush()
        release.set()
        assert await task == "first"
        assert recheck_calls == 1
        assert await repo.get("mk") is None


async def test_swr_failure_logging_redacts_key_and_payload(caplog) -> None:
    from pydantic import BaseModel

    class _Item(BaseModel):
        count: int

    store = MemoryCacheStore()
    mgr = CacheManager({"default": store})
    repo = mgr.platform()
    await store.put_entry("p:secret_tenant_key_marker", '{"count": 1}', 10, stale_ttl=30)
    store._entries["p:secret_tenant_key_marker"] = store._entries[
        "p:secret_tenant_key_marker"
    ].__class__(
        raw='{"count": 1}',
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
        stale_until=datetime.now(UTC) + timedelta(seconds=20),
    )

    with caplog.at_level("WARNING"):
        assert await repo.flexible(
            "secret_tenant_key_marker",
            10,
            30,
            lambda: {"count": "SUPER_SECRET_PAYLOAD_VALUE"},
            as_type=_Item,
        ) == _Item(count=1)
        await mgr.drain_background()

    assert "Cache SWR refresh failed for key hash" in caplog.text
    assert "CacheDecodeError" in caplog.text
    assert "secret_tenant_key_marker" not in caplog.text
    assert "SUPER_SECRET_PAYLOAD_VALUE" not in caplog.text
