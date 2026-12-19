"""Regression tests for Redis failover watermarks, cold-start quarantine, and 52-bit rollover."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from simple_module_core.cache._failover import FailoverCacheStore
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache._types import CacheUnavailableError
from simple_module_core.cache.manager import CacheManager
from simple_module_hosting.caching._redis import RedisCacheStore
from simple_module_hosting.caching._redis_scripts import _MAX_SEQ


class _FakeRedis:
    def __init__(self, *, time_offset_ms: int = 0) -> None:
        self.data: dict[str, str | bytes] = {}
        self.seqs: dict[str, int] = {}
        self.seq_state: dict[str, tuple[str, int]] = {}
        self.fail: Exception | None = None
        self.time_offset_ms = time_offset_ms
        self._ep_nonce = 0

    def _next_gen_wt(self, key: str, now_ms: int) -> tuple[str, str, str]:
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
        if self.fail is not None:
            raise self.fail
        keys = args[:numkeys]
        argv = args[numkeys:]
        now_ms = int(datetime.now(UTC).timestamp() * 1000) + self.time_offset_ms
        if "return {ep, g_str, wt}" in script:
            return list(self._next_gen_wt(keys[1], now_ms))
        key = keys[0]
        if "if not existing then return {now, false}" in script and "DEL" not in script:
            return [now_ms, self.data.get(key) or False]
        if "tonumber(doc.wt)" in script:
            raw = self.data.get(key)
            if raw is None:
                return 0
            doc = json.loads(raw)
            if doc.get("wt") is not None:
                if not doc.get("ep") or str(doc["ep"]) != str(argv[0]):
                    return 0
                cg, cs = int(argv[1]), int(argv[2])
                dg, ds = int(doc.get("g") or 0), int(doc["wt"])
                if dg > cg or (dg == cg and ds >= cs):
                    return 0
            self.data.pop(key, None)
            return 1
        if "redis.call('DEL', KEYS[1])" in script:
            return [now_ms, self.data.pop(key, None) or False]
        if "cjson.encode({v = ARGV[1]" in script:
            ep, g, wt = self._next_gen_wt(keys[1], now_ms)
            self.data[key] = json.dumps(
                {"v": argv[0], "e": now_ms + int(argv[1]), "s": None, "ep": ep, "g": g, "wt": wt}
            )
            return [1, ep, g, wt]
        return [1]

    async def scan(self, cursor=0, match="*", count=200):
        if self.fail is not None:
            raise self.fail
        return 0, [k for k in self.data if k.startswith(match.rstrip("*"))]

    async def delete(self, *keys):
        if self.fail is not None:
            raise self.fail
        return sum(1 for k in keys if self.data.pop(k, None) is not None)

    async def aclose(self) -> None:
        return None


async def test_redis_primary_recovery_does_not_resurrect_stale_write() -> None:
    now = 100.0
    fake = _FakeRedis()
    redis_prim = RedisCacheStore("redis://unused/0", factory=lambda: fake)
    assert redis_prim._seq_key.startswith("__sm_seq_v2__:")
    mem = MemoryCacheStore()
    fo = FailoverCacheStore([redis_prim, mem], backoff=5.0, clock=lambda: now)
    mgr = CacheManager({"default": fo})

    await mgr.default().platform().put("k", "1", 60)
    fake.fail = CacheUnavailableError("down")
    await mgr.default().platform().put("k", "2", 60)

    fake.fail = None
    now += 6.0
    assert await mgr.default().platform().get("k") is None


async def test_redis_cold_start_quarantines_unverified_stale_and_protects_independent() -> None:
    now = 100.0
    fake = _FakeRedis()
    redis_prim = RedisCacheStore("redis://unused/0", factory=lambda: fake)
    await redis_prim.put_entry("p:k", '"old"', ttl=60)
    await redis_prim.put_entry("p:keep", '"old-keep"', ttl=60)

    fake.fail = CacheUnavailableError("down")
    fo = FailoverCacheStore([redis_prim, MemoryCacheStore()], backoff=5.0, clock=lambda: now)
    mgr1 = CacheManager({"default": fo})
    mgr2 = CacheManager({"default": redis_prim})
    await mgr1.default().platform().forget("k")

    fake.fail = None
    await mgr2.default().platform().put("k2", "fresh-during-backoff", 60)
    now += 6.0
    assert await mgr1.default().platform().get("k") is None
    assert await mgr2.default().platform().get("k2") == "fresh-during-backoff"

    await mgr2.default().platform().put("k", "fresh-after-recovery", 60)
    assert await mgr1.default().platform().get("k") == "fresh-after-recovery"


async def test_redis_clock_regression_on_eviction_and_sequence_rollover() -> None:
    fake = _FakeRedis()
    store = RedisCacheStore("redis://unused/0", factory=lambda: fake)

    # Clock regresses across metadata eviction -> fail closed preserves replacement.
    await store.put_entry("t:1:k", '"old"', ttl=60)
    cutoff_ep1 = await store.acquire_write_stamp()
    fake.seq_state.pop(store._seq_key, None)
    fake.seqs.pop(store._seq_key, None)
    fake.time_offset_ms -= 1000
    await store.put_entry("t:1:k", '"replacement"', ttl=60)
    assert await store.forget_if_stale("t:1:k", cutoff_ep1) is False
    assert (await store.get_entry("t:1:k")).raw == '"replacement"'  # type: ignore[union-attr]

    # Rolling past _MAX_SEQ increments generation inside same epoch without wrapping to 0.
    fake.seqs[store._seq_key] = _MAX_SEQ - 1
    await store.put_entry("t:1:roll", '"before-roll"', ttl=60)
    cutoff_roll = await store.acquire_write_stamp()
    assert await store.forget_if_stale("t:1:roll", cutoff_roll) is True
    await store.put_entry("t:1:roll", '"after-roll"', ttl=60)
    assert await store.forget_if_stale("t:1:roll", cutoff_roll) is False
