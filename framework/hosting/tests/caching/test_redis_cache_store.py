"""Unit and optional live-server tests for ``RedisCacheStore``."""

from __future__ import annotations

import fnmatch
import json
import re
import uuid
from datetime import UTC, datetime

import pytest
from simple_module_core.cache._types import (
    MAX_SAFE_COUNTER,
    CacheDecodeError,
    CacheUnavailableError,
)
from simple_module_core.cache.repository import CacheRepository
from simple_module_hosting.caching._redis import RedisCacheStore, _decode_envelope, _escape_glob


def _redis_glob_to_regex(pattern: str) -> re.Pattern[str]:
    out = ["^"]
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "\\" and i + 1 < len(pattern):
            out.append(re.escape(pattern[i + 1]))
            i += 2
        elif ch == "*":
            out.append(".*")
            i += 1
        elif ch == "?":
            out.append(".")
            i += 1
        else:
            out.append(fnmatch.translate(ch).removeprefix("(?s:").removesuffix(")\\Z"))
            i += 1
    out.append("$")
    return re.compile("".join(out))


class _FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, str | bytes] = {}
        self.calls: list[tuple[str, ...]] = []
        self.fail: Exception | None = None

    def _check(self) -> None:
        if self.fail is not None:
            raise self.fail

    async def eval(self, script: str, numkeys: int, *args):
        self._check()
        keys = args[:numkeys]
        argv = args[numkeys:]
        now_ms = int(datetime.now(UTC).timestamp() * 1000)
        self.calls.append((keys[0], str(numkeys)))
        if "redis.call('MGET'" in script:
            return [now_ms, [self.data.get(k) for k in keys]]
        key = keys[0]
        if "if not existing then return {now, false}" in script and "DEL" not in script:
            return [now_ms, self.data.get(key) or False]
        if "tonumber(doc.wt)" in script:
            raw = self.data.get(key)
            if raw is None:
                return 0
            doc = json.loads(raw)
            if doc.get("wt") is not None and int(doc["wt"]) >= int(argv[0]):
                return 0
            self.data.pop(key, None)
            return 1
        if "redis.call('DEL', KEYS[1])" in script:
            return [now_ms, self.data.pop(key, None) or False]
        if "local MAX_SAFE" in script:
            raw = self.data.get(key)
            if raw == "bad":
                return [b"ERR_DECODE"]
            amount = int(argv[0])
            if abs(amount) > MAX_SAFE_COUNTER:
                return [b"ERR_OVERFLOW"]
            if raw is not None:
                doc = json.loads(raw)
                cur = int(doc["v"])
                if abs(cur) > MAX_SAFE_COUNTER or abs(cur + amount) > MAX_SAFE_COUNTER:
                    return [b"ERR_OVERFLOW"]
                doc["v"] = str(cur + amount)
                doc["wt"] = int(argv[2])
                self.data[key] = json.dumps(doc)
                return [b"OK", doc["v"].encode()]
            self.data[key] = json.dumps(
                {"v": str(amount), "e": now_ms + int(argv[1]), "s": None, "wt": int(argv[2])}
            )
            return [b"OK", str(amount).encode()]
        if "cjson.encode({v = ARGV[1]" in script:
            self.data[key] = json.dumps(
                {"v": argv[0], "e": now_ms + int(argv[1]), "s": None, "wt": int(argv[3])}
            )
            return 1
        return 1

    async def scan(self, cursor=0, match="*", count=200):
        self._check()
        self.calls.append(("SCAN", match))
        rx = _redis_glob_to_regex(match)
        return 0, [k for k in self.data if rx.match(k)]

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
    with pytest.raises(OverflowError):
        await store.increment_or_add("big", MAX_SAFE_COUNTER + 1, ttl=10)
    fake.data["sm:cache:too-big"] = json.dumps(
        {"v": str(MAX_SAFE_COUNTER + 1), "e": 9999999999999, "s": None}
    )
    with pytest.raises(OverflowError):
        await store.increment("too-big", -1)

    # Malformed envelopes raise CacheDecodeError on direct get(), but remember/flexible recover.
    for raw_bad in (b"\xff\xfe", b"not-json", '{"v": "x"}', '{"v": 1, "e": 9999999999999}'):
        with pytest.raises(CacheDecodeError):
            _decode_envelope(raw_bad)
    fake.data["sm:cache:p:corrupt"] = b"\xff\xfe"
    repo = CacheRepository(store).platform()
    assert await repo.remember("corrupt", 10, lambda: "healed") == "healed"
    fake.data["sm:cache:p:corrupt_swr"] = '{"v": "x"}'
    assert await repo.flexible("corrupt_swr", 10, 20, lambda: "healed-swr") == "healed-swr"

    await store.put_entry("t:1:*k", '"star"', ttl=10)
    await store.put_entry("t:1:keep", '"stay"', ttl=10)
    assert await store.forget("t:1:k") is True
    assert await store.flush(prefix="t:1:*") == 1
    assert ("SCAN", r"sm:cache:t:1:\**") in fake.calls
    assert await store.get_entry("t:1:keep") is not None

    fake.fail = ConnectionError("down")
    with pytest.raises(CacheUnavailableError):
        await store.get_entry("t:1:k")
    await store.aclose()


async def test_redis_cache_store_live_roundtrip(redis_server) -> None:
    store = RedisCacheStore(redis_server)
    prefix = f"live:{uuid.uuid4().hex}:"
    try:
        await store.put_entry(f"{prefix}k", '"v1"', ttl=10, stale_ttl=30)
        assert await store.add_entry(f"{prefix}k", '"v2"', ttl=10) is False
        entry = await store.get_entry(f"{prefix}k")
        assert entry is not None and entry.raw == '"v1"'
        assert await store.touch(f"{prefix}k", 20) is True
        assert (
            await store.increment_or_add(f"{prefix}c", MAX_SAFE_COUNTER, ttl=20) == MAX_SAFE_COUNTER
        )
        with pytest.raises(OverflowError):
            await store.increment(f"{prefix}c", 1)
        pulled = await store.pull_entry(f"{prefix}k")
        assert pulled is not None and pulled.raw == '"v1"'
        assert await store.flush(prefix=prefix) == 1
    finally:
        await store.flush(prefix=prefix)
        await store.aclose()


async def test_redis_forget_if_stale_preserves_newer_writes() -> None:
    from simple_module_core.cache._types import next_write_stamp

    fake = _FakeRedis()
    store = RedisCacheStore("redis://unused/0", factory=lambda: fake)
    await store.put_entry("t:1:v", '"old"', ttl=60)
    cutoff = next_write_stamp()
    await store.put_entry("t:1:v", '"newer"', ttl=60)
    assert await store.forget_if_stale("t:1:v", cutoff) is False
    assert (await store.get_entry("t:1:v")).raw == '"newer"'  # type: ignore[union-attr]

    later = next_write_stamp()
    assert await store.flush_if_stale(prefix="t:1:", before_stamp=later) == 1
    assert await store.get_entry("t:1:v") is None
