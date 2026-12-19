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
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache._types import MAX_SAFE_COUNTER, CacheDecodeError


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
    with pytest.raises(OverflowError):
        check_counter_range(10**5000)
    deep_json = ("[" * 10000) + "1" + ("]" * 10000)
    with pytest.raises(CacheDecodeError):
        decode_value(deep_json)
    with pytest.raises(CacheDecodeError):
        decode_value(deep_json, as_type=list)
    with pytest.raises(CacheDecodeError):
        parse_counter(deep_json)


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

    # Memory store enforces exact 53-bit signed range on both result and stored value.
    mem = MemoryCacheStore()
    await mem.put_entry("big", str(MAX_SAFE_COUNTER), ttl=60)
    with pytest.raises(OverflowError):
        await mem.increment("big", 1)
    await mem.put_entry("too-big", str(MAX_SAFE_COUNTER + 1), ttl=60)
    with pytest.raises(OverflowError):
        await mem.increment("too-big", -1)


async def test_union_type_order_preserved_in_codec_and_memo() -> None:
    import os
    import typing
    from typing import Annotated

    from pydantic import Field
    from simple_module_core.cache._codec import _ADAPTER_CACHE, decode_value
    from simple_module_core.cache.manager import CacheManager
    from simple_module_core.runtime.memo import request_memo_scope

    untyped_tuple = typing.Tuple  # noqa: UP006

    # JSON string "1" coerces to int under int|float and float under float|int.
    assert type(decode_value('"1"', as_type=int | float)) is int
    assert type(decode_value('"1"', as_type=float | int)) is float
    assert decode_value("5", as_type=Annotated[int, Field(gt=0)]) == 5

    # typing.Tuple (untyped tuple) and tuple[()] (empty tuple) remain distinct.
    assert decode_value("[1]", as_type=untyped_tuple) == (1,)
    with pytest.raises(CacheDecodeError):
        decode_value("[1]", as_type=tuple[()])

    mgr = CacheManager.in_memory()
    await mgr.platform().put("u", "1", 60)
    await mgr.platform().put("tup", [1], 60)
    with request_memo_scope():
        memo = mgr.platform().memo()
        v_int = await memo.get("u", as_type=int | float)
        v_float = await memo.get("u", as_type=float | int)
        assert type(v_int) is int and v_int == 1
        assert type(v_float) is float and v_float == 1.0
        assert await memo.get("tup", as_type=untyped_tuple) == (1,)
        with pytest.raises(CacheDecodeError):
            await memo.get("tup", as_type=tuple[()])

    if hasattr(os, "register_at_fork"):
        import signal
        import time

        _ADAPTER_CACHE._lock.acquire()
        try:
            pid = os.fork()
            if pid == 0:
                try:
                    assert decode_value("42", as_type=int) == 42
                    os._exit(0)
                except BaseException:
                    os._exit(1)
            deadline = time.monotonic() + 5.0
            status = 0
            waited = 0
            while time.monotonic() < deadline:
                waited, status = os.waitpid(pid, os.WNOHANG)
                if waited == pid:
                    break
            if waited != pid:
                os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)
                pytest.fail("Child deadlocked on inherited _ADAPTER_CACHE._lock")
            assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0
        finally:
            _ADAPTER_CACHE._lock.release()
