"""Regression tests for Redis failover watermarks, cold-start quarantine, and 52-bit rollover."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from simple_module_core.cache._codec import check_counter_range
from simple_module_core.cache._failover import FailoverCacheStore
from simple_module_core.cache._failover_member import FailoverMemberStore
from simple_module_core.cache._failover_replay import compact_stale_keys_locked
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache._types import MAX_SAFE_COUNTER, CacheUnavailableError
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

    def evict(self, seq_key: str | None = None) -> None:
        if seq_key is None:
            self.seq_state.clear()
            self.seqs.clear()
        else:
            self.seq_state.pop(seq_key, None)
            self.seqs.pop(seq_key, None)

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

    def _forget_before(self, key: str, argv: tuple[str, ...], *, checked: bool = False):
        raw = self.data.get(key)
        if raw is None:
            return [0] if checked else 0
        doc = json.loads(raw)
        if doc.get("wt") is not None:
            if not doc.get("ep") or str(doc["ep"]) != str(argv[0]):
                return [-1, doc.get("ep") or ""] if checked else 0
            cg, cs = int(argv[1]), int(argv[2])
            dg, ds = int(doc.get("g") or 0), int(doc["wt"])
            if dg > cg or (dg == cg and ds >= cs):
                return [0] if checked else 0
        self.data.pop(key, None)
        return [1] if checked else 1

    def _forget_unless_allowed(self, key: str, seq_key: str, argv: tuple[str, ...]) -> int:
        raw = self.data.get(key)
        if raw is None:
            return 0
        doc = json.loads(raw)
        if doc.get("wt") is not None and doc.get("ep"):
            dep, dg, ds = str(doc["ep"]), int(doc.get("g") or 0), int(doc["wt"])
            cur_ep = self.seq_state[seq_key][0] if seq_key in self.seq_state else None
            saw_cur = False
            for i in range(0, len(argv), 3):
                if cur_ep and str(argv[i]) == cur_ep:
                    saw_cur = True
                if dep == str(argv[i]):
                    cg, cs = int(argv[i + 1]), int(argv[i + 2])
                    if dg > cg or (dg == cg and ds >= cs):
                        return 0
            if cur_ep and not saw_cur and dep == cur_ep:
                return 0
        self.data.pop(key, None)
        return 1

    async def eval(self, script: str, numkeys: int, *args):
        if self.fail is not None:
            raise self.fail
        keys, argv = args[:numkeys], args[numkeys:]
        now_ms = int(datetime.now(UTC).timestamp() * 1000) + self.time_offset_ms
        if "HGET', KEYS[1], 'ep'" in script:
            return self.seq_state[keys[0]][0] if keys[0] in self.seq_state else False
        if "return {ep, g_str, wt}" in script:
            return list(self._next_gen_wt(keys[1], now_ms))
        key = keys[0]
        if "if not existing then return {now, false}" in script and "DEL" not in script:
            return [now_ms, self.data.get(key) or False]
        if "saw_cur" in script:
            return self._forget_unless_allowed(key, keys[1], argv)
        if "tonumber(doc.wt)" in script:
            return self._forget_before(key, argv, checked="return {-1" in script)
        if "redis.call('DEL', KEYS[1])" in script:
            return [now_ms, self.data.pop(key, None) or False]
        if "local MAX_SAFE" in script:
            amount = int(argv[0])
            check_counter_range(amount)
            ep, g, wt = self._next_gen_wt(keys[1], now_ms)
            raw = self.data.get(key)
            if raw is not None:
                doc = json.loads(raw)
                cur = int(doc["v"])
                if abs(cur) > MAX_SAFE_COUNTER or abs(cur + amount) > MAX_SAFE_COUNTER:
                    return [b"ERR_OVERFLOW"]
                doc["v"], doc["ep"], doc["g"], doc["wt"] = str(cur + amount), ep, g, wt
                self.data[key] = json.dumps(doc)
                return [b"OK", doc["v"].encode(), ep.encode(), g.encode(), wt.encode()]
            doc = {
                "v": str(amount),
                "e": now_ms + int(argv[1]),
                "s": None,
                "ep": ep,
                "g": g,
                "wt": wt,
            }
            self.data[key] = json.dumps(doc)
            return [b"OK", str(amount).encode(), ep.encode(), g.encode(), wt.encode()]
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


async def test_redis_backoff_extrapolation_quarantines_other_worker_write() -> None:
    now = 100.0
    fake = _FakeRedis()
    redis_prim = RedisCacheStore("redis://unused/0", factory=lambda: fake)
    assert redis_prim._seq_key.startswith("__sm_seq_v2__:")
    fo = FailoverCacheStore([redis_prim, MemoryCacheStore()], backoff=5.0, clock=lambda: now)
    mgr1 = CacheManager({"default": fo})
    mgr2 = CacheManager({"default": RedisCacheStore("redis://unused/0", factory=lambda: fake)})

    # Establish last observed stamp at seq 1, then another worker writes seq 2 before outage.
    await mgr1.default().platform().put("other", "1", 60)
    await mgr2.default().platform().put("k", "from-worker-2", 60)

    fake.fail = CacheUnavailableError("down")
    await mgr1.default().platform().forget("k")

    fake.fail = None
    now += 6.0
    assert await mgr1.default().platform().get("k") is None

    await mgr2.default().platform().put("k", "fresh-after", 60)
    assert await mgr1.default().platform().get("k") == "fresh-after"


async def test_redis_cold_start_epoch_eviction_and_atomic_counter_quarantine() -> None:
    now = 100.0
    fake = _FakeRedis()
    redis_prim = RedisCacheStore("redis://unused/0", factory=lambda: fake)
    await redis_prim.put_entry("p:k", '"old"', ttl=60)
    await redis_prim.put_entry("p:cnt", "100", ttl=60)

    # Cold-start outage establishes prefix quarantine in epA, then sequence evicts to epB.
    fake.fail = CacheUnavailableError("down")
    fo = FailoverCacheStore([redis_prim, MemoryCacheStore()], backoff=5.0, clock=lambda: now)
    mgr1 = CacheManager({"default": fo})
    redis_w2 = RedisCacheStore("redis://unused/0", factory=lambda: fake)
    mgr2 = CacheManager({"default": redis_w2})
    await mgr1.default().platform().flush()

    # Recover in epA: verify quarantine works on ep0 entries & counter resets atomically.
    fake.fail = None
    fake.evict(redis_prim._seq_key)
    now += 6.0
    assert await mgr1.default().platform().get("k") is None
    assert await mgr1.default().platform().increment_or_add("cnt", 1, ttl=60) == 1

    # Evict sequence a SECOND time (epA -> epB) and write via mgr2 FIRST before mgr1 writes!
    fake.evict(redis_prim._seq_key)
    await mgr2.default().platform().put("w_epB_first", "visible-epB", 60)
    assert await mgr1.default().platform().get("w_epB_first") == "visible-epB"

    # Overlapping key/prefix quarantine (e.g. w_epB_first=10, cnt_epB=20) picks strictest bound!
    await mgr2.default().platform().put("cnt2", 100, 60)
    st_mid = await redis_w2.acquire_write_stamp()
    await mgr2.default().platform().put("cnt2", 200, 60)
    st_strict = await redis_w2.acquire_write_stamp()
    fo._quarantine.mark_prefix(0, redis_prim, "p:", st_mid)
    fo._quarantine.mark_key(0, redis_prim, "p:cnt2", st_strict, cap=1000)
    assert await mgr1.default().platform().increment_or_add("cnt2", 1, ttl=60) == 1

    # Mixed-epoch compaction with regressed clock forces recovery watermark instead of numeric min!
    fake.evict(redis_prim._seq_key)
    fake.time_offset_ms -= 10_000
    ep_b_st1 = await redis_w2.acquire_write_stamp()
    pending_k = {"t:A:k0": (st_strict, False), "t:A:k1": (ep_b_st1, False)}
    pending_f: list[str | None] = []
    cutoffs: dict[str | None, tuple[int | None, int | None, bool]] = {}
    compact_stale_keys_locked(pending_k, pending_f, cutoffs, redis_prim)
    assert cutoffs["t:A:"][2] is True

    # Delayed response from retired epoch must not promote old epoch or overwrite _last_write.
    await redis_prim._record_parts("1", "0", "999")
    assert redis_prim._epoch_order.get(1) is None

    # Failed refresh during read falls back cleanly to healthy secondary without poisoning cache.
    mem_sec = MemoryCacheStore()
    await mem_sec.put_entry("p:fb", '"from-sec"', 60)
    fo_fb = FailoverCacheStore([redis_prim, mem_sec], backoff=5.0, clock=lambda: now)
    fo_fb._quarantine.mark_key(0, redis_prim, "p:fb", st_strict, cap=1000)
    fake.data["sm:cache:p:fb"] = json.dumps(
        {"v": '"old-unknown-ep"', "e": 9999999999999, "s": None, "ep": "99999", "g": "0", "wt": "1"}
    )
    orig_acq = redis_prim.acquire_write_stamp

    async def boom_acq():
        raise CacheUnavailableError("temp")

    redis_prim.acquire_write_stamp = boom_acq  # type: ignore[method-assign]
    assert (await fo_fb.get_entry("p:fb")).raw == '"from-sec"'  # type: ignore[union-attr]
    assert 99999 not in redis_prim._checked_epochs
    redis_prim.acquire_write_stamp = orig_acq  # type: ignore[method-assign]


async def test_redis_first_observed_epoch_quarantines_older_redis_entries() -> None:
    fake = _FakeRedis()
    old_worker = RedisCacheStore("redis://unused/0", factory=lambda: fake)
    await old_worker.increment_or_add("p:stale", 100, ttl=60)
    await old_worker.increment_or_add("p:sib", 100, ttl=60)
    fake.seq_state.pop(old_worker._seq_key, None)
    fake.seqs.pop(old_worker._seq_key, None)
    fake.time_offset_ms += 5

    # New worker first observes epoch B; Redis still holds epoch-A entries.
    redis_new = RedisCacheStore("redis://unused/0", factory=lambda: fake)
    mem = MemoryCacheStore()
    fo = FailoverCacheStore([mem, redis_new])
    st_b = await redis_new.acquire_write_stamp()
    fo._mark_stale_keys(1, ["p:stale"], stamp=st_b)
    await fo.sync_member(redis_new)
    await fo.put_entry(
        "p:sib", '"from-mem"', 60
    )  # triggers immediate sibling invalidation on redis_new

    async def down(_key: str, *_args: object, **_kwargs: object) -> object:
        raise CacheUnavailableError("mem down")

    mem.get_entry = mem.increment_or_add = down  # type: ignore[method-assign]
    for k in ("p:stale", "p:sib"):
        assert await fo.get_entry(k) is None and await fo.increment_or_add(k, 1, ttl=60) == 1

    # 1,001 healthy sibling invalidations on Redis must NOT quarantine unrelated counters.
    r3 = RedisCacheStore("redis://unused/0", factory=_FakeRedis)
    fo3 = FailoverCacheStore([MemoryCacheStore(), r3])
    await r3.increment_or_add("t:1:keep", 100, ttl=60)
    for i in range(1001):
        await fo3.put_entry(f"t:1:w{i}", '"v"', 60)
    assert not fo3._quarantine._keys[1] and not fo3._quarantine._prefixes[1]
    assert await r3.increment_or_add("t:1:keep", 1, ttl=60) == 101

    # Superseded write stamp reservation retries against promoted epoch so fresh reads stay visible.
    f4 = _FakeRedis()
    r4 = RedisCacheStore("redis://unused/0", factory=lambda: f4)
    fo4 = FailoverCacheStore([MemoryCacheStore(), r4])
    await r4.acquire_write_stamp()
    f4.evict()
    orig_cur, orig_forget = r4._current_ep, r4.forget_if_stale_checked

    async def race_cur() -> int | None:
        f4.evict()
        r4._current_ep = orig_cur  # type: ignore[method-assign]
        await r4.acquire_write_stamp()
        return await orig_cur()

    async def delayed_forget(k: str, stamp: int) -> tuple[bool, bool]:
        await r4.put_entry(k, '"3"', 60)
        return await orig_forget(k, stamp)

    r4._current_ep, r4.forget_if_stale_checked = race_cur, delayed_forget  # type: ignore[method-assign]
    await fo4.put_entry("p:k", '"2"', 60)
    assert (await FailoverMemberStore(r4, [fo4]).get_entry("p:k")).raw == '"3"'  # type: ignore[union-attr]
