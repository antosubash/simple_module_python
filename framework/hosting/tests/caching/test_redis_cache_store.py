"""Unit and optional live-server tests for ``RedisCacheStore``."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from simple_module_core.cache._types import CacheDecodeError, CacheUnavailableError
from simple_module_hosting.caching._redis import RedisCacheStore, _escape_glob


class _FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.calls: list[tuple[str, ...]] = []
        self.fail: Exception | None = None

    def _check(self) -> None:
        if self.fail is not None:
            raise self.fail

    async def get(self, key: str):
        self._check()
        return self.data.get(key)

    async def mget(self, keys: list[str]):
        self._check()
        return [self.data.get(k) for k in keys]

    async def eval(self, script: str, numkeys: int, *args):
        self._check()
        key = args[0]
        self.calls.append((key, str(numkeys)))
        if "local val = string.format" in script:
            return [b"ERR_DECODE"] if self.data.get(key) == "bad" else [b"OK", b"5"]
        if "redis.call('DEL', KEYS[1])" in script:
            return self.data.pop(key, None) or False
        if "cjson.encode({v = ARGV[1]" in script:
            now_ms = int(datetime.now(UTC).timestamp() * 1000)
            self.data[key] = json.dumps({"v": args[1], "e": now_ms + int(args[2]), "s": None})
            return 1
        return 1

    async def scan(self, cursor=0, match="*", count=200):
        self._check()
        self.calls.append(("SCAN", match))
        return 0, list(self.data.keys())

    async def delete(self, *keys):
        self._check()
        removed = 0
        for key in keys:
            removed += 1 if self.data.pop(key, None) is not None else 0
        return removed

    async def aclose(self) -> None:
        return None


async def test_redis_cache_store_unit_envelope_errors_and_flush() -> None:
    fake = _FakeRedis()
    store = RedisCacheStore("redis://unused/0", factory=lambda: fake)

    assert _escape_glob("a*b?c[1]") == r"a\*b\?c\[1\]"
    await store.put_entry("t:1:k", '"hello"', ttl=10)
    entry = await store.get_entry("t:1:k")
    assert entry is not None and entry.raw == '"hello"'
    assert (await store.many_entries(["t:1:k", "missing"]))["t:1:k"].raw == '"hello"'
    assert await store.increment_or_add("cnt", 5, ttl=10) == 5

    fake.data["sm:cache:bad"] = "bad"
    with pytest.raises(CacheDecodeError):
        await store.increment("bad")

    assert await store.forget("t:1:k") is True
    assert await store.flush(prefix="t:1:*") == 1
    assert ("SCAN", r"sm:cache:t:1:\**") in fake.calls

    fake.fail = ConnectionError("down")
    with pytest.raises(CacheUnavailableError):
        await store.get_entry("t:1:k")
    await store.aclose()


async def test_redis_cache_store_live_roundtrip(redis_server) -> None:
    store = RedisCacheStore(redis_server)
    try:
        await store.put_entry("live:k", '"v1"', ttl=10, stale_ttl=30)
        assert await store.add_entry("live:k", '"v2"', ttl=10) is False
        entry = await store.get_entry("live:k")
        assert entry is not None and entry.raw == '"v1"'
        assert await store.touch("live:k", 20) is True
        assert await store.increment_or_add("live:c", 2, ttl=20) == 2
        assert await store.increment("live:c", 3) == 5
        pulled = await store.pull_entry("live:k")
        assert pulled is not None and pulled.raw == '"v1"'
        assert await store.flush(prefix="live:") == 1
    finally:
        await store.aclose()
