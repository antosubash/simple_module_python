"""Tests for cache codec and core ``CacheStore`` implementations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import pytest
from pydantic import BaseModel
from simple_module_core.cache._codec import (
    check_counter_range,
    decode_value,
    encode_validated,
    encode_value,
    parse_counter,
)
from simple_module_core.cache._discard import DiscardCacheStore
from simple_module_core.cache._failover import FailoverCacheStore
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache._types import (
    MAX_SAFE_COUNTER,
    CacheDecodeError,
    CacheUnavailableError,
    StoredEntry,
)


class _SampleModel(BaseModel):
    name: str
    count: int
    amount: Decimal


@dataclass(frozen=True)
class _SampleDataclass:
    uid: UUID
    when: datetime


def test_codec_roundtrips_json_types_and_rejects_mismatch() -> None:
    assert decode_value(encode_value(None)) is None
    assert decode_value(encode_value(True)) is True
    assert decode_value(encode_value({"a": [1, 2]})) == {"a": [1, 2]}

    model = _SampleModel(name="alpha", count=3, amount=Decimal("12.34"))
    raw_model = encode_value(model, as_type=_SampleModel)
    assert decode_value(raw_model, as_type=_SampleModel) == model

    dc = _SampleDataclass(
        uid=UUID("12345678-1234-5678-1234-567812345678"),
        when=datetime(2026, 6, 1, 12, 0, tzinfo=UTC),
    )
    raw_dc = encode_value(dc, as_type=_SampleDataclass)
    assert decode_value(raw_dc, as_type=_SampleDataclass) == dc

    with pytest.raises(CacheDecodeError):
        decode_value('{"name": "bad"}', as_type=_SampleModel)
    with pytest.raises(CacheDecodeError):
        decode_value("not-json")
    assert parse_counter("42") == 42
    for bad in ("true", "1.5", '"7"', "null"):
        with pytest.raises(CacheDecodeError):
            parse_counter(bad)
    assert encode_validated("42", as_type=int) == (42, "42")
    with pytest.raises(CacheDecodeError):
        encode_validated("not-an-int", as_type=int)
    with pytest.raises(OverflowError):
        check_counter_range(MAX_SAFE_COUNTER + 1)


async def test_memory_store_ttl_swr_and_atomic_ops(clock) -> None:
    clock.freeze("2026-06-01T12:00:00+00:00")
    store = MemoryCacheStore()

    await store.put_entry("k", '"v1"', ttl=10, stale_ttl=30)
    assert await store.add_entry("k", '"v2"', ttl=10) is False
    entry = await store.get_entry("k")
    assert entry is not None and entry.raw == '"v1"' and entry.is_fresh(clock.now)

    assert await store.touch("k", 20) is True
    clock.advance(seconds=21)
    stale = await store.get_entry("k")
    assert stale is not None and stale.is_stale(clock.now)
    assert await store.add_entry("k", '"replaced"', ttl=10) is True
    assert (await store.pull_entry("k")) is not None
    assert await store.get_entry("k") is None

    assert await store.increment("cnt") is None
    assert await store.increment_or_add("cnt", 2, ttl=10) == 2
    assert await store.increment("cnt", 3) == 5
    await store.put_many_entries({"a:1": "1", "a:2": "2", "b:1": "3"}, ttl=5)
    assert await store.flush(prefix="a:") == 2
    clock.advance(seconds=6)
    assert await store.prune() == 1
    clock.advance(seconds=5)
    assert await store.prune() == 1


async def test_discard_store_misses_and_noops() -> None:
    store = DiscardCacheStore()
    await store.put_entry("k", "1", ttl=60)
    assert await store.get_entry("k") is None
    assert await store.add_entry("k", "1", ttl=60) is True
    assert await store.many_entries(["k"]) == {}
    assert await store.pull_entry("k") is None
    assert await store.touch("k", 10) is False
    assert await store.increment("k") is None
    assert await store.increment_or_add("k", 5, ttl=10) == 5
    assert await store.forget("k") is False
    assert await store.flush() == 0
    assert await store.prune() == 0
    await store.aclose()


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

    async def flush(self, *, prefix: str | None = None) -> int:
        self._check()
        return await super().flush(prefix=prefix)

    async def prune(self) -> int:
        self._check()
        return await super().prune()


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

    # Seed stale value on primary, then fail primary and write/forget on secondary.
    await primary.put_entry("k", '"stale"', ttl=60)
    await secondary.put_entry("only-secondary", '"old"', ttl=60)
    primary.fail = True
    await store.put_entry("k", '"fresh"', ttl=60)
    assert await store.forget("only-secondary") is True
    assert await secondary.get_entry("only-secondary") is None

    # Forget while primary is down must replay once primary recovers so "stale" cannot return.
    assert await store.forget("k") is True
    primary.fail = False
    now += 6.0
    assert await store.get_entry("k") is None

    # Broadcast flush reaches secondary even when primary returns 0.
    await secondary.put_entry("p:1", "1", ttl=60)
    assert await store.flush(prefix="p:") == 1
    assert await secondary.get_entry("p:1") is None

    # Memory store enforces exact 53-bit signed range on both result and stored value.
    await secondary.put_entry("big", str(MAX_SAFE_COUNTER), ttl=60)
    with pytest.raises(OverflowError):
        await secondary.increment("big", 1)
    await secondary.put_entry("too-big", str(MAX_SAFE_COUNTER + 1), ttl=60)
    with pytest.raises(OverflowError):
        await secondary.increment("too-big", -1)


async def test_failover_compaction_concurrent_replay_and_second_outage() -> None:
    import asyncio

    now = 100.0
    primary = _FlakyStore(fail=True)
    secondary = MemoryCacheStore()
    store = FailoverCacheStore([primary, secondary], backoff=5.0, clock=lambda: now)

    # 1. Second outage after primary recovery must not resurrect stale fallback values.
    await store.put_entry("t:1:k", '"v1"', ttl=60)
    assert (await secondary.get_entry("t:1:k")) is not None
    primary.fail = False
    now += 6.0
    await store.put_entry("t:1:k", '"v2"', ttl=60)
    primary.fail = True
    assert await store.get_entry("t:1:k") is None

    # 2. >1000 missed invalidations compact by scope without erasing unrelated apps.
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

    # 3. Concurrent reads of the exact replayed key wait for replay to finish (no stale hit).
    await primary.put_entry("t:1:replay-k", '"stale"', ttl=60)
    primary.fail = True
    assert await store.forget("t:1:replay-k") is False
    primary.fail = False
    now += 6.0

    orig_forget = primary.forget
    gate = asyncio.Event()
    started = asyncio.Event()

    async def gated_forget(key: str) -> bool:
        if key == "t:1:replay-k":
            started.set()
            await gate.wait()
        return await orig_forget(key)

    primary.forget = gated_forget  # type: ignore[method-assign]
    t1 = asyncio.create_task(store.get_entry("t:1:replay-k"))
    t2 = asyncio.create_task(store.get_entry("t:1:replay-k"))
    await started.wait()
    gate.set()
    assert await asyncio.gather(t1, t2) == [None, None]
