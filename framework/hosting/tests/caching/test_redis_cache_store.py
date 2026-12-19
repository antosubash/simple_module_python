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
from simple_module_hosting.caching import _redis_codec
from simple_module_hosting.caching._redis import RedisCacheStore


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
    def __init__(self, *, time_offset_ms: int = 0) -> None:
        self.data: dict[str, str | bytes] = {}
        self.seqs: dict[str, int] = {}
        self.seq_state: dict[str, tuple[str, int]] = {}
        self.calls: list[tuple[str, ...]] = []
        self.fail: Exception | None = None
        self.time_offset_ms = time_offset_ms
        self._ep_nonce = 0

    def _check(self) -> None:
        if self.fail is not None:
            raise self.fail

    def _next_gen_wt(self, key: str, now_ms: int) -> tuple[str, str, str]:
        from simple_module_hosting.caching._redis_scripts import _MAX_SEQ

        if key not in self.seq_state:
            self._ep_nonce += 1
            ep = str(now_ms * 1000 + self._ep_nonce)
            self.seq_state[key] = (ep, 0)
            self.seqs.setdefault(key, 0)
        ep, gen = self.seq_state[key]
        s_num = self.seqs.get(key, 0) + 1
        if s_num > _MAX_SEQ:
            gen += 1
            s_num = 1
            self.seq_state[key] = (ep, gen)
        self.seqs[key] = s_num
        return ep, str(gen), str(s_num)

    async def eval(self, script: str, numkeys: int, *args):
        self._check()
        keys = args[:numkeys]
        argv = args[numkeys:]
        now_ms = int(datetime.now(UTC).timestamp() * 1000) + self.time_offset_ms
        self.calls.append((keys[0], str(numkeys)))
        if "HGET', KEYS[1], 'ep'" in script:
            return self.seq_state[keys[0]][0] if keys[0] in self.seq_state else False
        if "return {ep, g_str, wt}" in script:
            return list(self._next_gen_wt(keys[1], now_ms))
        if "redis.call('MGET'" in script:
            return [now_ms, [self.data.get(k) for k in keys]]
        key = keys[0]
        if "if not existing then return {now, false}" in script and "DEL" not in script:
            return [now_ms, self.data.get(key) or False]
        if "tonumber(doc.wt)" in script:
            raw = self.data.get(key)
            if raw is None:
                return [0] if "return {-1" in script else 0
            doc = json.loads(raw)
            if doc.get("wt") is not None:
                if not doc.get("ep") or str(doc["ep"]) != str(argv[0]):
                    return [-1, doc.get("ep") or ""] if "return {-1" in script else 0
                cg, cs = int(argv[1]), int(argv[2])
                dg, ds = int(doc.get("g") or 0), int(doc["wt"])
                if dg > cg or (dg == cg and ds >= cs):
                    return [0] if "return {-1" in script else 0
            self.data.pop(key, None)
            return [1] if "return {-1" in script else 1
        if "redis.call('DEL', KEYS[1])" in script:
            return [now_ms, self.data.pop(key, None) or False]
        if "local MAX_SAFE" in script:
            raw = self.data.get(key)
            if raw == "bad":
                return [b"ERR_DECODE"]
            amount = int(argv[0])
            if abs(amount) > MAX_SAFE_COUNTER:
                return [b"ERR_OVERFLOW"]
            ep, g, wt = self._next_gen_wt(keys[1], now_ms)
            if raw is not None:
                doc = json.loads(raw)
                cur = int(doc["v"])
                if abs(cur) > MAX_SAFE_COUNTER or abs(cur + amount) > MAX_SAFE_COUNTER:
                    return [b"ERR_OVERFLOW"]
                doc["v"] = str(cur + amount)
                doc["ep"], doc["g"], doc["wt"] = ep, g, wt
                self.data[key] = json.dumps(doc)
                return [b"OK", doc["v"].encode(), ep.encode(), g.encode(), wt.encode()]
            self.data[key] = json.dumps(
                {
                    "v": str(amount),
                    "e": now_ms + int(argv[1]),
                    "s": None,
                    "ep": ep,
                    "g": g,
                    "wt": wt,
                }
            )
            return [b"OK", str(amount).encode(), ep.encode(), g.encode(), wt.encode()]
        if "cjson.encode({v = ARGV[1]" in script:
            ep, g, wt = self._next_gen_wt(keys[1], now_ms)
            self.data[key] = json.dumps(
                {"v": argv[0], "e": now_ms + int(argv[1]), "s": None, "ep": ep, "g": g, "wt": wt}
            )
            return [1, ep, g, wt]
        return [1]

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

    assert _redis_codec.escape_glob("a*b?c[1]") == r"a\*b\?c\[1\]"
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
            _redis_codec.decode_envelope(raw_bad)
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
    fake = _FakeRedis()
    store = RedisCacheStore("redis://unused/0", factory=lambda: fake)
    await store.put_entry("t:1:v", '"old"', ttl=60)
    cutoff = await store.acquire_write_stamp()
    await store.put_entry("t:1:v", '"newer"', ttl=60)
    assert await store.forget_if_stale("t:1:v", cutoff) is False
    assert (await store.get_entry("t:1:v")).raw == '"newer"'  # type: ignore[union-attr]

    later = await store.acquire_write_stamp()
    assert await store.flush_if_stale(prefix="t:1:", before_stamp=later) == 1
    assert await store.get_entry("t:1:v") is None

    fake.data["sm:cache:t:1:badep"] = json.dumps({"v": '"x"', "wt": "1", "ep": "bad-ep"})
    assert await store.forget_if_stale_checked("t:1:badep", later) == (False, True)
    assert await store.flush_if_stale_checked(prefix="t:1:", before_stamp=later) == (0, True)


async def test_redis_skewed_clocks_and_decimal_string_precision(clock) -> None:
    from simple_module_core.cache._failover import FailoverCacheStore
    from simple_module_core.cache._memory import MemoryCacheStore
    from simple_module_core.cache.manager import CacheManager

    # Simulate Redis server clock +600s ahead AND 16-digit sequence counter.
    fake = _FakeRedis(time_offset_ms=600_000)
    redis_sec = RedisCacheStore("redis://unused/0", factory=lambda: fake)
    fake.seqs[redis_sec._seq_key] = 1_790_000_000_000_000

    p1 = MemoryCacheStore()
    await redis_sec.put_entry("p:stale", '"old"', ttl=60)
    await redis_sec.put_entry("p:k", '"old-k"', ttl=60)
    assert isinstance(json.loads(fake.data["sm:cache:p:k"])["wt"], str)

    clock.freeze("2026-06-01T11:59:00+00:00")
    fo1 = FailoverCacheStore([p1, redis_sec])
    mgr1 = CacheManager({"default": fo1})
    for k, v in (("stale", "from-p1"), ("k", "from-p1")):
        await mgr1.default().platform().put(k, v, 60)

    clock.freeze("2026-06-01T12:01:00+00:00")
    mgr2 = CacheManager({"default": redis_sec})
    await mgr2.default().platform().put("k", "newer-p2", 60)

    # Simulate primary failure -> replay removes stale entry and keeps genuinely newer write.
    async def fail_get(_key: str):
        raise CacheUnavailableError("down")

    p1.get_entry = fail_get  # type: ignore[method-assign]
    assert await fo1.get_entry("p:stale") is None
    assert (await fo1.get_entry("p:k")).raw == '"newer-p2"'  # type: ignore[union-attr]


async def test_redis_sequence_eviction_preserves_newer_and_removes_older() -> None:
    fake = _FakeRedis()
    store = RedisCacheStore("redis://unused/0", factory=lambda: fake)

    await store.put_entry("t:1:old", '"gen1-old"', ttl=60)
    await store.put_entry("t:1:k", '"gen1-k"', ttl=60)
    cutoff_gen1 = await store.acquire_write_stamp()

    # Evict the sequence hash (e.g. Redis allkeys-* maxmemory policy); sequence resets to wt="1".
    fake.seq_state.pop(store._seq_key, None)
    fake.seqs.pop(store._seq_key, None)
    fake.time_offset_ms += 5
    await store.put_entry("t:1:k", '"gen2-newer"', ttl=60)

    # Gen1 cutoff fails closed across epoch loss and preserves gen2 write even with wt=="1".
    assert await store.forget_if_stale("t:1:k", cutoff_gen1) is False
    assert (await store.get_entry("t:1:k")).raw == '"gen2-newer"'  # type: ignore[union-attr]

    # Gen2 cutoff removes older gen2 writes while preserving newer and other-epoch keys.
    cutoff_gen2 = await store.acquire_write_stamp()
    await store.put_entry("t:1:after", '"gen2-after"', ttl=60)
    assert await store.flush_if_stale(prefix="t:1:", before_stamp=cutoff_gen2) == 1
    assert await store.get_entry("t:1:k") is None
    assert (await store.get_entry("t:1:after")).raw == '"gen2-after"'  # type: ignore[union-attr]
