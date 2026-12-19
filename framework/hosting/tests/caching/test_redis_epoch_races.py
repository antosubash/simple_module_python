"""Regression tests for Redis epoch races, clock regression, and cross-epoch flushes."""

from __future__ import annotations

import asyncio
import concurrent.futures
import fnmatch
import json
import threading
from datetime import UTC, datetime
from typing import Any

from simple_module_core.cache._failover import FailoverCacheStore
from simple_module_core.cache._failover_replay import mark_stale_flush
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache._types import CacheUnavailableError
from simple_module_hosting.caching._redis import RedisCacheStore
from simple_module_hosting.caching._redis_scripts import _MAX_SEQ


class _RaceRedis:
    def __init__(self) -> None:
        self.data: dict[str, str | bytes] = {}
        self.seqs: dict[str, int] = {}
        self.seq_state: dict[str, tuple[str, int]] = {}
        self.time_offset_ms = 0
        self._ep_nonce = 0

    def evict_seq(self, seq_key: str, delta_ms: int = 5) -> None:
        self.seq_state.pop(seq_key, None)
        self.seqs.pop(seq_key, None)
        self.time_offset_ms += delta_ms

    def next_gen_wt(self, key: str, now_ms: int) -> tuple[str, str, str]:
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
        keys, argv = args[:numkeys], args[numkeys:]
        now_ms = int(datetime.now(UTC).timestamp() * 1000) + self.time_offset_ms
        if "HGET', KEYS[1], 'ep'" in script:
            return self.seq_state[keys[0]][0] if keys[0] in self.seq_state else False
        if "return {ep, g_str, wt}" in script:
            return list(self.next_gen_wt(keys[1], now_ms))
        key = keys[0]
        if "if not existing then return {now, false}" in script and "DEL" not in script:
            return [now_ms, self.data.get(key) or False]
        if "saw_cur" in script:
            raw = self.data.get(key)
            if raw is None:
                return 0
            doc = json.loads(raw)
            if doc.get("wt") is not None and doc.get("ep"):
                dep, dg, ds = str(doc["ep"]), int(doc.get("g") or 0), int(doc["wt"])
                cur_ep = self.seq_state[keys[1]][0] if keys[1] in self.seq_state else None
                saw_cur = False
                for i in range(0, len(argv), 3):
                    saw_cur = saw_cur or (cur_ep is not None and str(argv[i]) == cur_ep)
                    if dep == str(argv[i]) and (dg, ds) >= (int(argv[i + 1]), int(argv[i + 2])):
                        return 0
                if cur_ep and not saw_cur and dep == cur_ep:
                    return 0
            self.data.pop(key, None)
            return 1
        if "tonumber(doc.wt)" in script:
            checked = "return {-1" in script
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
        if "local MAX_SAFE" in script:
            cur_val = int(json.loads(self.data[key])["v"]) if key in self.data else 0
            val = str(cur_val + int(argv[0]))
            ep, g, wt = self.next_gen_wt(keys[1], now_ms)
            self.data[key] = json.dumps(
                {"v": val, "e": now_ms + int(argv[1]), "s": None, "ep": ep, "g": g, "wt": wt}
            )
            return [b"OK", val.encode(), ep.encode(), g.encode(), wt.encode()]
        if "cjson.encode({v = ARGV[1]" in script:
            ep, g, wt = self.next_gen_wt(keys[1], now_ms)
            self.data[key] = json.dumps(
                {"v": argv[0], "e": now_ms + int(argv[1]), "s": None, "ep": ep, "g": g, "wt": wt}
            )
            return [1, ep, g, wt]
        return [1]

    async def scan(self, *, cursor: int = 0, match: str = "*", count: int = 100):
        del cursor, count
        regex = match.replace("\\*", "*").replace("\\?", "?")
        return 0, [k for k in list(self.data) if fnmatch.fnmatchcase(k, regex)]

    async def aclose(self) -> None:
        return None


async def test_redis_delayed_current_ep_revalidation_and_post_commit_failure() -> None:
    fake, store = _store_pair()
    mem = MemoryCacheStore()
    fo = FailoverCacheStore([store, mem])

    st_a = await store.acquire_write_stamp()
    fake.evict_seq(store._seq_key)
    ep_b, gen_b, wt_b = fake.next_gen_wt(store._seq_key, 1000)

    gate = asyncio.Event()
    entered = asyncio.Event()
    orig_cur = store._current_ep

    async def slow_cur() -> int | None:
        entered.set()
        await gate.wait()
        return int(ep_b)

    store._current_ep = slow_cur  # type: ignore[method-assign]
    task_b = asyncio.create_task(store._record_parts(ep_b, gen_b, wt_b))
    await entered.wait()

    # Epoch C promotes before B's _current_ep finishes!
    fake.evict_seq(store._seq_key)
    store._current_ep = orig_cur  # type: ignore[method-assign]
    st_c = await store.acquire_write_stamp()
    assert store.is_stamp_after_or_equal(st_c, st_a)

    gate.set()
    await task_b
    ep_c = st_c >> 84
    assert store._active_ep == ep_c
    assert int(ep_b) not in store._epoch_order or (
        store._epoch_order[ep_c] > store._epoch_order[int(ep_b)]
    )

    # Post-commit _CURRENT_EP failure after increment_or_add must NOT retry increment on mem.
    fake.evict_seq(store._seq_key, 0)

    async def fail_cur() -> int | None:
        raise CacheUnavailableError("ep check down")

    store._current_ep = fail_cur  # type: ignore[method-assign]
    assert await fo.increment_or_add("p:post_cnt", 5, ttl=60) == 5
    assert await mem.get_entry("p:post_cnt") is None
    store._current_ep = orig_cur  # type: ignore[method-assign]

    # Cross-epoch flush merge + global-flush pruning preserve older-epoch invalidations.
    pf: dict[str, tuple[int | None, bool]] = {"p:k": (st_a, False)}
    pl: list[str | None] = []
    fc: dict[str | None, tuple[int | None, int | None, bool]] = {}
    mark_stale_flush(pf, pl, fc, "t:1:", st_a, store=store)
    mark_stale_flush(pf, pl, fc, "t:1:", st_c, store=store)
    assert fc["t:1:"][:2] == (st_c, st_c) and fc["t:1:"][2] is False
    mark_stale_flush(pf, pl, fc, None, st_c, store=store)
    assert "p:k" in pf and "t:1:" in pl


async def test_redis_clock_regression_on_eviction_and_sequence_rollover() -> None:
    fake, store = _store_pair()

    await store.put_entry("t:1:k", '"old"', ttl=60)
    cutoff_ep1 = await store.acquire_write_stamp()
    fake.evict_seq(store._seq_key, -1000)
    await store.put_entry("t:1:k", '"replacement"', ttl=60)
    assert await store.forget_if_stale("t:1:k", cutoff_ep1) is False
    assert (await store.get_entry("t:1:k")).raw == '"replacement"'  # type: ignore[union-attr]

    fake.seqs[store._seq_key] = _MAX_SEQ - 1
    await store.put_entry("t:1:roll", '"before-roll"', ttl=60)
    cutoff_roll = await store.acquire_write_stamp()
    assert await store.forget_if_stale("t:1:roll", cutoff_roll) is True
    await store.put_entry("t:1:roll", '"after-roll"', ttl=60)
    assert await store.forget_if_stale("t:1:roll", cutoff_roll) is False


def _store_pair() -> tuple[_RaceRedis, RedisCacheStore]:
    fake = _RaceRedis()
    return fake, RedisCacheStore("redis://unused/0", factory=lambda: fake)


async def test_redis_cross_epoch_replay_preserves_fresh_and_quarantines_compacted_old() -> None:
    fake, redis = _store_pair()
    fo = FailoverCacheStore([mem := MemoryCacheStore(), redis])

    await redis.increment_or_add("t:1:old", 100, ttl=60)
    st_a = await redis.acquire_write_stamp()
    fake.evict_seq(redis._seq_key)
    st_b = await redis.acquire_write_stamp()
    fo._mark_stale_flush(1, "t:1:", stamp=st_a)
    fo._mark_stale_flush(1, "t:1:", stamp=st_b)
    await redis.increment_or_add("t:1:fresh", 200, ttl=60)
    await fo.sync_member(redis)

    async def down(_key: str, *_args: object, **_kwargs: object) -> object:
        raise CacheUnavailableError("mem down")

    mem.get_entry = mem.increment_or_add = down  # type: ignore[method-assign]
    assert (await fo.get_entry("t:1:fresh")).raw == "200"  # type: ignore[union-attr]
    assert await fo.increment_or_add("t:1:fresh", 1, ttl=60) == 201
    assert await fo.get_entry("t:1:old") is None
    assert await fo.increment_or_add("t:1:old", 1, ttl=60) == 1

    # Compacted epoch-A keys followed by an explicit epoch-B prefix flush keep epoch-A blocked.
    fake2, redis2 = _store_pair()
    fo2 = FailoverCacheStore([mem2 := MemoryCacheStore(), redis2])
    await redis2.increment_or_add("t:2:k_0", 100, ttl=60)
    st_a2 = await redis2.acquire_write_stamp()
    fo2._mark_stale_keys(1, [f"t:2:k_{i}" for i in range(1001)], stamp=st_a2)
    fake2.evict_seq(redis2._seq_key)
    st_b2 = await redis2.acquire_write_stamp()
    fo2._mark_stale_flush(1, "t:2:", stamp=st_b2)
    await fo2.sync_member(redis2)
    mem2.get_entry = mem2.increment_or_add = down  # type: ignore[method-assign]
    assert await fo2.get_entry("t:2:k_0") is None
    assert await fo2.increment_or_add("t:2:k_0", 1, ttl=60) == 1


async def test_redis_cross_thread_epoch_promotion_preserves_monotonic_order() -> None:
    fake2, store2 = _store_pair()
    await store2.acquire_write_stamp()
    fake2.evict_seq(store2._seq_key)
    ep2_b, gen2_b, wt2_b = fake2.next_gen_wt(store2._seq_key, 1000)
    fake2.evict_seq(store2._seq_key)
    ep2_c, gen2_c, wt2_c = fake2.next_gen_wt(store2._seq_key, 1000)
    io_barrier = threading.Barrier(2, timeout=5.0)
    hook_lock = threading.Lock()
    first_in = False
    first_entered, allow_first = threading.Event(), threading.Event()
    second_interleaved = threading.Event()
    orig_prom = store2._promote_epoch_locked
    cur_calls = 0

    def wrapped_prom(ep_int: int) -> None:
        nonlocal first_in
        wait_first = False
        with hook_lock:
            if not first_in:
                first_in = True
                wait_first = True
                first_entered.set()
            elif not allow_first.is_set():
                second_interleaved.set()
        if wait_first:
            allow_first.wait(5)
        orig_prom(ep_int)

    b_tid: int | None = None
    b_calls = 0

    def run_tagged(is_b: bool, coro: Any) -> int:
        nonlocal b_tid
        if is_b:
            b_tid = threading.get_ident()
        return asyncio.run(coro)

    async def marked_cur2() -> int | None:
        nonlocal b_calls, cur_calls
        is_b = threading.get_ident() == b_tid
        with hook_lock:
            cur_calls += 1
            call_no = cur_calls
            if is_b:
                b_calls += 1
                bc = b_calls
            else:
                bc = 0
        if call_no <= 2:
            io_barrier.wait()
        return int(ep2_b) if (is_b and bc == 1) else int(ep2_c)

    store2._promote_epoch_locked = wrapped_prom  # type: ignore[method-assign]
    store2._current_ep = marked_cur2  # type: ignore[method-assign]
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        fb = pool.submit(run_tagged, True, store2._record_parts(ep2_b, gen2_b, wt2_b))
        fc = pool.submit(run_tagged, False, store2._record_parts(ep2_c, gen2_c, wt2_c))
        assert first_entered.wait(5)
        assert not second_interleaved.wait(0.05)
        allow_first.set()
        fb.result(timeout=5)
        fc.result(timeout=5)
    assert store2._active_ep == int(ep2_c)
    assert store2._last_write is not None and (store2._last_write[0] >> 84) == int(ep2_c)
