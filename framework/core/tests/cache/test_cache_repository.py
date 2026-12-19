"""Tests for ``CacheRepository``: tenancy, ops, ``remember``, ``lock``, and invalidation."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from pydantic import BaseModel
from simple_module_core.access.tenancy import MissingTenantError, TenancyMode
from simple_module_core.cache._keys import lease_name_for_cache
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache._types import (
    CACHE_KEY_MAX_LENGTH,
    LEASE_NAME_MAX_LENGTH,
    CacheDecodeError,
)
from simple_module_core.cache.manager import CacheManager
from simple_module_core.cache.repository import CacheRepository
from simple_module_core.eventing._invalidation_message import Invalidation
from simple_module_core.eventing.invalidation import InvalidationBus
from simple_module_core.runtime.leases import LeaseNotAcquiredError
from simple_module_db.scoping.tenancy import all_tenants, tenant_context


class _Widget(BaseModel):
    title: str


def test_for_tenant_rejects_invalid_ids() -> None:
    repo = CacheRepository(MemoryCacheStore(), tenancy_mode=TenancyMode.MULTI)
    for bad in ("", "platform", "bad/id", "has space"):
        with pytest.raises(ValueError):
            repo.for_tenant(bad)


async def test_multi_tenant_fails_closed_and_isolates_scopes() -> None:
    store = MemoryCacheStore()
    repo = CacheRepository(store, prefix="app", tenancy_mode=TenancyMode.MULTI)

    with pytest.raises(MissingTenantError):
        await repo.get("k")
    with all_tenants(), pytest.raises(MissingTenantError):
        await repo.get("k")

    with tenant_context("acme"):
        await repo.put("k", "acme-val", timedelta(seconds=30))
        assert await repo.get("k") == "acme-val"
    with tenant_context("beta"):
        assert await repo.get("k") is None
        await repo.put("k", "beta-val", 30)

    assert await repo.for_tenant("acme").get("k") == "acme-val"
    assert await repo.platform().get("k") is None
    await repo.platform().put("k", "global", 30)
    assert await repo.platform().get("k") == "global"
    assert await repo.for_tenant("acme").flush() == 1
    assert await repo.for_tenant("beta").get("k") == "beta-val"
    assert await repo.platform().get("k") == "global"


async def test_single_tenant_uses_default_and_supports_core_ops(clock) -> None:
    clock.freeze("2026-06-01T12:00:00+00:00")
    repo = CacheRepository(MemoryCacheStore(), default_tenant_id="home")

    assert await repo.get("missing", "d") == "d"
    assert await repo.has("missing") is False
    await repo.put("w", {"title": "Gear"}, 60)
    assert (await repo.get("w", as_type=_Widget)) == _Widget(title="Gear")
    assert await repo.add("w", {"title": "Other"}, 60) is False
    assert await repo.touch("w", 120) is True
    assert await repo.pull("w") == {"title": "Gear"}
    assert await repo.has("w") is False

    await repo.put_many({"a": 1, "b": 2}, 10)
    assert await repo.many(["a", "b", "c"]) == {"a": 1, "b": 2}
    assert await repo.increment_or_add("hits", 2, ttl=10) == 2
    assert await repo.increment("hits", 5) == 7
    assert await repo.forget("a") is True
    clock.advance(seconds=11)
    assert await repo.many(["b", "hits"]) == {}

    with pytest.raises(ValueError):
        await repo.put("bad", 1, 0)
    with pytest.raises(ValueError):
        await repo.put("bad", 1, -5)
    with pytest.raises(ValueError):
        await repo.put("bad", 1, True)


async def test_remember_coalesces_recomputes_decode_error_and_skips_exceptions() -> None:
    repo = CacheRepository(MemoryCacheStore())
    gate = asyncio.Event()
    calls = 0

    async def slow_factory() -> dict[str, int]:
        nonlocal calls
        calls += 1
        await gate.wait()
        return {"v": calls}

    tasks = [asyncio.create_task(repo.remember("shared", 60, slow_factory)) for _ in range(5)]
    await asyncio.sleep(0)
    gate.set()
    results = await asyncio.gather(*tasks)
    assert calls == 1
    assert results == [{"v": 1}] * 5

    # Corrupt payload raises CacheDecodeError on get(), but remember() recomputes.
    await repo.put("typed", {"wrong": 1}, 60)
    with pytest.raises(CacheDecodeError):
        await repo.get("typed", as_type=_Widget)
    rebuilt = await repo.remember("typed", 60, lambda: _Widget(title="Fixed"), as_type=_Widget)
    assert rebuilt == _Widget(title="Fixed")

    # Exceptions are never cached.
    with pytest.raises(RuntimeError, match="boom"):
        await repo.remember("err", 60, lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    assert await repo.has("err") is False

    # Optional cross-process lease path succeeds cleanly.
    val = await repo.remember("locked", 60, lambda: "ok", lock=True, lock_ttl=5)
    assert val == "ok"


async def test_lock_and_invalidation_bus_bridge() -> None:
    repo = CacheRepository(MemoryCacheStore(), prefix="app").platform()
    async with repo.lock("job", ttl=10, blocking=False):
        with pytest.raises(LeaseNotAcquiredError):
            async with repo.lock("job", ttl=10, blocking=False):
                pass

    bus = InvalidationBus()
    repo.bind_invalidation(bus, "items")
    await repo.put("one", 1, 60)
    await repo.put("two", 2, 60)
    await bus.publish("items", "one")
    assert await repo.has("one") is False
    assert await repo.has("two") is True
    await bus.publish("items", None)
    assert await repo.has("two") is False

    repo.bind_invalidation(bus, "mapped", key_fn=lambda inv: f"k:{inv.key}" if inv.key else None)
    await repo.put("k:7", 7, 60)
    await bus.publish("mapped", "7")
    assert await repo.has("k:7") is False


async def test_colon_tenant_isolation_key_limits_and_remote_tenant_invalidation() -> None:
    store = MemoryCacheStore()
    mgr = CacheManager({"default": store}, prefix="app:one", tenancy_mode=TenancyMode.MULTI)
    t_a = mgr.for_tenant("a")
    t_ab = mgr.for_tenant("a:b")

    await t_ab.put("k", "from-ab", 60)
    await t_a.put("b:k", "from-a", 60)
    assert await t_ab.get("k") == "from-ab"
    assert await t_a.get("b:k") == "from-a"
    assert await t_a.flush() == 1
    assert await t_ab.get("k") == "from-ab"

    # Key length limits (512 max) on single and batch ops + bounded lease names (<= 255).
    sample_prefix = t_a._scope_prefix()
    max_key = "x" * (CACHE_KEY_MAX_LENGTH - len(sample_prefix))
    await t_a.put(max_key, 1, 60)
    assert await t_a.get(max_key) == 1
    assert len(lease_name_for_cache("lock", t_a._full_key(max_key))) <= LEASE_NAME_MAX_LENGTH
    over_key = max_key + "z"
    for call in (
        t_a.get(over_key),
        t_a.many([over_key]),
        t_a.put_many({over_key: 1}, 60),
    ):
        with pytest.raises(ValueError, match="maximum length"):
            await call

    # Remote invalidation with no ambient tenant targets only the payload's tenant.
    bus = InvalidationBus(origin="worker-1")
    mgr.default().bind_invalidation(bus, "tenant-items")
    await t_a.put("item", "v-a", 60)
    await t_ab.put("item", "v-ab", 60)
    wire = Invalidation(
        channel="tenant-items", key="item", origin="worker-2", tenant_id="a"
    ).to_wire()
    await bus.deliver(wire)
    assert await t_a.get("item") is None
    assert await t_ab.get("item") == "v-ab"

    # flush_app clears this app's prefixed keys while leaving other apps intact.
    await store.put_entry("a:other:p:keep", '"stay"', 60)
    assert await mgr.flush_app() >= 1
    assert await store.get_entry("a:other:p:keep") is not None

    # Distinct app prefixes including colons never collide or cross-flush.
    prefixes = ("app", "app:", ":app", ":", "")
    repos = [CacheManager({"default": store}, prefix=p).platform() for p in prefixes]
    for idx, r in enumerate(repos):
        await r.put("k", idx, 60)
    for idx, r in enumerate(repos):
        assert await r.get("k") == idx
    assert await repos[0].flush() == 1
    assert await repos[0].get("k") is None
    for idx in range(1, len(repos)):
        assert await repos[idx].get("k") == idx
