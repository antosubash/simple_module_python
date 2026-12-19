"""Tests for ``FailoverCacheStore`` backoff, invalidation broadcast, and recovery replay."""

from __future__ import annotations

import asyncio

import pytest
from simple_module_core.cache._failover import FailoverCacheStore
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache._types import CacheUnavailableError, StoredEntry


class _FlakyStore(MemoryCacheStore):
    def __init__(self, fail: bool = True) -> None:
        super().__init__()
        self.fail = fail
        self.calls = 0

    def _check(self) -> None:
        if self.fail:
            raise CacheUnavailableError("boom")

    async def get_entry(self, key: str) -> StoredEntry | None:
        self.calls += 1
        self._check()
        return await super().get_entry(key)

    async def put_entry(self, key: str, raw: str, ttl: float, *, stale_ttl=None) -> None:
        self._check()
        await super().put_entry(key, raw, ttl, stale_ttl=stale_ttl)

    async def add_entry(self, key: str, raw: str, ttl: float, *, stale_ttl=None) -> bool:
        self._check()
        return await super().add_entry(key, raw, ttl, stale_ttl=stale_ttl)

    async def many_entries(self, keys):
        self._check()
        return await super().many_entries(keys)

    async def put_many_entries(self, items, ttl: float) -> None:
        self._check()
        await super().put_many_entries(items, ttl)

    async def pull_entry(self, key: str):
        self._check()
        return await super().pull_entry(key)

    async def touch(self, key: str, ttl: float) -> bool:
        self._check()
        return await super().touch(key, ttl)

    async def increment(self, key: str, amount: int = 1):
        self._check()
        return await super().increment(key, amount)

    async def increment_or_add(self, key: str, amount: int = 1, *, ttl: float) -> int:
        self._check()
        return await super().increment_or_add(key, amount, ttl=ttl)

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

    async def prune(self) -> int:
        self._check()
        return await super().prune()

    async def acquire_write_stamp(self) -> int:
        self._check()
        return await super().acquire_write_stamp()


async def test_failover_store_backs_off_warns_once_and_recovers(caplog) -> None:
    now = 100.0
    primary = _FlakyStore(fail=True)
    secondary = MemoryCacheStore()
    await secondary.put_entry("k", '"fallback"', ttl=60)
    store = FailoverCacheStore(
        [primary, secondary], backoff=5.0, warn_every=60.0, clock=lambda: now
    )

    with caplog.at_level("WARNING"):
        assert (await store.get_entry("k")).raw == '"fallback"'
        assert (await store.get_entry("k")).raw == '"fallback"'
    assert primary.calls == 1
    assert caplog.text.count("failing over") == 1

    primary.fail = False
    await primary.put_entry("k", '"primary"', ttl=60)
    now += 6.0
    assert (await store.get_entry("k")).raw == '"primary"'

    broken = FailoverCacheStore([_FlakyStore(fail=True)], backoff=5.0, clock=lambda: now)
    with pytest.raises(CacheUnavailableError):
        await broken.get_entry("k")


async def test_failover_broadcasts_invalidations_and_replays_on_recovery() -> None:
    now = 100.0
    primary = _FlakyStore(fail=False)
    secondary = MemoryCacheStore()
    store = FailoverCacheStore([primary, secondary], backoff=5.0, clock=lambda: now)

    await primary.put_entry("k", '"stale"', ttl=60)
    await secondary.put_entry("only-secondary", '"old"', ttl=60)
    primary.fail = True
    await store.put_entry("k", '"fresh"', ttl=60)
    assert await store.forget("only-secondary") is True
    assert await secondary.get_entry("only-secondary") is None

    assert await store.forget("k") is True
    primary.fail = False
    now += 6.0
    assert await store.get_entry("k") is None

    await secondary.put_entry("p:1", "1", ttl=60)
    assert await store.flush(prefix="p:") == 1
    assert await secondary.get_entry("p:1") is None


async def test_failover_compaction_concurrent_replay_and_second_outage() -> None:
    now = 100.0
    primary = _FlakyStore(fail=True)
    secondary = MemoryCacheStore()
    store = FailoverCacheStore([primary, secondary], backoff=5.0, clock=lambda: now)

    await store.put_entry("t:1:k", '"v1"', ttl=60)
    assert (await secondary.get_entry("t:1:k")) is not None
    primary.fail = False
    now += 6.0
    await store.put_entry("t:1:k", '"v2"', ttl=60)
    primary.fail = True
    assert await store.get_entry("t:1:k") is None

    primary.fail = False
    now += 6.0
    await primary.put_entry("a:other:p:keep", '"stay"', ttl=60)
    await primary.put_entry("a:app1:t:1:stale", '"drop"', ttl=60)
    primary.fail = True
    for i in range(1005):
        await store.forget(f"a:app1:t:1:k{i}")
    assert store._pending_flushes[0] == ["a:app1:t:1:"]
    primary.fail = False
    now += 6.0
    assert (await store.get_entry("a:other:p:keep")).raw == '"stay"'
    assert await primary.get_entry("a:app1:t:1:stale") is None

    await primary.put_entry("t:1:replay-k", '"stale"', ttl=60)
    primary.fail = True
    assert await store.forget("t:1:replay-k") is False
    primary.fail = False
    now += 6.0

    orig_forget = primary.forget_if_stale
    gate = asyncio.Event()
    started = asyncio.Event()

    async def gated_forget(key: str, stamp: int) -> bool:
        if key == "t:1:replay-k":
            started.set()
            await gate.wait()
        return await orig_forget(key, stamp)

    primary.forget_if_stale = gated_forget  # type: ignore[method-assign]
    t1 = asyncio.create_task(store.get_entry("t:1:replay-k"))
    t2 = asyncio.create_task(store.get_entry("t:1:replay-k"))
    await started.wait()
    gate.set()
    assert await asyncio.gather(t1, t2) == [None, None]
    primary.forget_if_stale = orig_forget  # type: ignore[method-assign]

    await primary.put_entry("t:1:cancel-k", '"stale"', ttl=60)
    primary.fail = True
    assert await store.forget("t:1:cancel-k") is False
    primary.fail = False
    now += 6.0

    calls = 0
    gate2 = asyncio.Event()
    owner_started = asyncio.Event()

    async def cancel_aware_forget(key: str, stamp: int) -> bool:
        nonlocal calls
        if key == "t:1:cancel-k":
            calls += 1
            if calls == 1:
                owner_started.set()
                await gate2.wait()
        return await orig_forget(key, stamp)

    primary.forget_if_stale = cancel_aware_forget  # type: ignore[method-assign]
    r_owner = asyncio.create_task(store.get_entry("t:1:cancel-k"))
    r_waiter = asyncio.create_task(store.get_entry("t:1:cancel-k"))
    r_survivor = asyncio.create_task(store.get_entry("t:1:cancel-k"))
    await owner_started.wait()
    r_waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await r_waiter
    r_owner.cancel()
    with pytest.raises(asyncio.CancelledError):
        await r_owner
    assert await r_survivor is None
    assert await primary.get_entry("t:1:cancel-k") is None
