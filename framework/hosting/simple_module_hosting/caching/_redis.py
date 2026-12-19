"""Redis :class:`~simple_module_core.cache._types.CacheStore` using lazy ``redis.asyncio``."""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from typing import Any

from simple_module_core.cache._codec import check_counter_range
from simple_module_core.cache._types import CacheDecodeError, CacheUnavailableError, StoredEntry
from simple_module_core.runtime.datetimes import utcnow

from simple_module_hosting.caching import _redis_codec as _codec
from simple_module_hosting.caching import _redis_scripts as _scripts
from simple_module_hosting.locking._redis_pool import RedisClientPool

_KEY_PREFIX = "sm:cache:"
_SCAN_COUNT = 200
_MGET_CHUNK = 500


class RedisCacheStore:
    """Shared cache backed by Redis JSON envelopes under ``sm:cache:``."""

    uncertain_backoff_stamps = True

    def __init__(self, url: str, *, factory: Any = None, key_prefix: str = _KEY_PREFIX) -> None:
        self._key_prefix = key_prefix
        self._seq_key = f"__sm_seq_v2__:{key_prefix}"
        self._pool = RedisClientPool(url, factory=factory, socket_timeout=1.0, retry_attempts=0)
        self._last_write: tuple[int, int] | None = None
        self._active_ep: int | None = None
        self._epoch_ver = 0
        self._epoch_order: dict[int, int] = {}
        self._checked_epochs: set[int] = set()

    def _rkey(self, key: str) -> str:
        return f"{self._key_prefix}{key}"

    async def _current_ep(self) -> int | None:
        raw = await self._call(lambda r: r.eval(_scripts._CURRENT_EP, 1, self._seq_key))
        return None if raw is None or raw is False else int(_codec.decode_text(raw))

    def _promote_epoch(self, ep_int: int) -> None:
        if ep_int not in self._epoch_order:
            self._epoch_order[ep_int] = len(self._epoch_order) + 1
        self._active_ep = ep_int
        self._epoch_ver += 1

    async def _record_parts(
        self, ep: Any, gen: Any, wt: Any, *, raise_on_fail: bool = False
    ) -> int:
        ep_int = int(_codec.decode_text(ep))
        stamp = _scripts.pack_stamp(
            ep_int, int(_codec.decode_text(gen)), int(_codec.decode_text(wt))
        )
        if self._active_ep is None:
            self._promote_epoch(ep_int)
        else:
            while ep_int != self._active_ep:
                ver = self._epoch_ver
                try:
                    live_ep = await self._current_ep()
                except CacheUnavailableError:
                    if raise_on_fail:
                        raise
                    return stamp
                if self._epoch_ver != ver:
                    continue
                if live_ep != ep_int:
                    return stamp
                self._promote_epoch(ep_int)
                break
        if self._last_write is None or self.is_stamp_after_or_equal(stamp, self._last_write[0]):
            self._last_write = (stamp, time.monotonic_ns() // 1000)
        return stamp

    def last_write_stamp_info(self) -> tuple[int, int] | None:
        return self._last_write

    async def acquire_write_stamp(self) -> int:
        """Reserve the next monotonic write stamp from Redis's shared sequence hash."""
        res = await self._call(
            lambda r: r.eval(_scripts._SEQ_NEXT, 2, self._seq_key, self._seq_key)
        )
        return await self._record_parts(res[0], res[1], res[2], raise_on_fail=True)

    @staticmethod
    def same_epoch(a: int, b: int) -> bool:
        return _scripts.unpack_stamp(a)[0] == _scripts.unpack_stamp(b)[0]

    def backoff_write_stamp(self, last_stamp: int | None, elapsed_us: int) -> int | None:
        """Advance past the last observed Redis write without overtaking newer writes."""
        del elapsed_us
        return None if last_stamp is None else _scripts.next_backoff_stamp(last_stamp)

    def is_stamp_after_or_equal(self, entry_stamp: int | None, watermark: int) -> bool:
        if entry_stamp is None:
            return False
        e_ep, e_g, e_s = _scripts.unpack_stamp(entry_stamp)
        w_ep, w_g, w_s = _scripts.unpack_stamp(watermark)
        if e_ep == w_ep:
            return (e_g, e_s) >= (w_g, w_s)
        e_rank, w_rank = self._epoch_order.get(e_ep), self._epoch_order.get(w_ep)
        return e_rank is not None and w_rank is not None and e_rank > w_rank

    async def refresh_epoch_for_stamp(self, entry_stamp: int | None) -> None:
        if entry_stamp is None:
            return
        ep, _, _ = _scripts.unpack_stamp(entry_stamp)
        if ep not in self._epoch_order and ep not in self._checked_epochs:
            await self.acquire_write_stamp()
            if ep not in self._epoch_order:
                self._checked_epochs.add(ep)

    async def forget_unless_allowed(self, key: str, watermarks: Sequence[int]) -> bool:
        args = _codec.build_allowed_args(watermarks, self._epoch_order)
        if not args:
            return await self.forget(key)
        res = await self._call(
            lambda r: r.eval(
                _scripts._FORGET_UNLESS_ALLOWED, 2, self._rkey(key), self._seq_key, *args
            )
        )
        return bool(int(res))

    async def _call(self, fn: Any) -> Any:
        try:
            return await fn(self._pool.acquire_client())
        except _codec.redis_unavailable_types() as exc:
            raise CacheUnavailableError("Redis cache store unavailable") from exc

    async def get_entry(self, key: str) -> StoredEntry | None:
        res = await self._call(lambda r: r.eval(_scripts._GET, 1, self._rkey(key)))
        now_ms, raw = res[0], res[1]
        return _codec.decode_envelope(
            raw,
            observed_at=_codec.ts_from_ms(now_ms, field="TIME"),
            observed_mono=time.monotonic(),
        )

    async def put_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> None:
        stale_ms = _codec.ms(stale_ttl) if stale_ttl is not None else 0
        res = await self._call(
            lambda r: r.eval(
                _scripts._PUT, 2, self._rkey(key), self._seq_key, raw, _codec.ms(ttl), stale_ms
            )
        )
        if isinstance(res, (list, tuple)) and len(res) >= 4:
            await self._record_parts(res[1], res[2], res[3])

    async def add_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> bool:
        stale_ms = _codec.ms(stale_ttl) if stale_ttl is not None else 0
        res = await self._call(
            lambda r: r.eval(
                _scripts._ADD, 2, self._rkey(key), self._seq_key, raw, _codec.ms(ttl), stale_ms
            )
        )
        ok = bool(int(res[0] if isinstance(res, (list, tuple)) else res))
        if ok and isinstance(res, (list, tuple)) and len(res) >= 4:
            await self._record_parts(res[1], res[2], res[3])
        return ok

    async def many_entries(self, keys: Sequence[str]) -> dict[str, StoredEntry]:
        if not keys:
            return {}
        out: dict[str, StoredEntry] = {}
        for idx in range(0, len(keys), _MGET_CHUNK):
            chunk = keys[idx : idx + _MGET_CHUNK]
            rkeys = [self._rkey(k) for k in chunk]
            res = await self._call(lambda r, rk=rkeys: r.eval(_scripts._MGET, len(rk), *rk))
            observed_at = _codec.ts_from_ms(res[0], field="TIME")
            observed_mono = time.monotonic()
            for key, raw in zip(chunk, res[1], strict=True):
                entry = _codec.decode_envelope(
                    raw, observed_at=observed_at, observed_mono=observed_mono
                )
                if entry is not None:
                    out[key] = entry
        return out

    async def put_many_entries(self, items: Mapping[str, str], ttl: float) -> None:
        if not items:
            return
        ttl_ms = _codec.ms(ttl)

        async def _op(r: Any) -> Any:
            pipe = r.pipeline(transaction=True)
            for key, raw in items.items():
                pipe.eval(_scripts._PUT, 2, self._rkey(key), self._seq_key, raw, ttl_ms, 0)
            return await pipe.execute()

        results = await self._call(_op)
        if results and isinstance(results[-1], (list, tuple)) and len(results[-1]) >= 4:
            await self._record_parts(results[-1][1], results[-1][2], results[-1][3])

    async def pull_entry(self, key: str) -> StoredEntry | None:
        res = await self._call(lambda r: r.eval(_scripts._PULL, 1, self._rkey(key)))
        now_ms, raw = res[0], res[1]
        if raw is None or raw is False:
            return None
        return _codec.decode_envelope(
            raw,
            observed_at=_codec.ts_from_ms(now_ms, field="TIME"),
            observed_mono=time.monotonic(),
        )

    async def touch(self, key: str, ttl: float) -> bool:
        res = await self._call(
            lambda r: r.eval(_scripts._TOUCH, 2, self._rkey(key), self._seq_key, _codec.ms(ttl))
        )
        ok = bool(int(res[0] if isinstance(res, (list, tuple)) else res))
        if ok and isinstance(res, (list, tuple)) and len(res) >= 4:
            await self._record_parts(res[1], res[2], res[3])
        return ok

    async def _run_increment(self, key: str, amount: int, ttl_ms: int) -> int | None:
        check_counter_range(amount)
        res = await self._call(
            lambda r: r.eval(_scripts._INCREMENT, 2, self._rkey(key), self._seq_key, amount, ttl_ms)
        )
        status = _codec.decode_text(res[0])
        if status == "NIL":
            return None
        if status == "ERR_DECODE":
            raise CacheDecodeError("Cached counter must be a JSON integer")
        if status == "ERR_OVERFLOW":
            raise OverflowError("Cache counter value exceeds exact 53-bit signed range")
        if len(res) >= 5:
            await self._record_parts(res[2], res[3], res[4])
        return int(_codec.decode_text(res[1]))

    async def increment(self, key: str, amount: int = 1) -> int | None:
        return await self._run_increment(key, amount, 0)

    async def increment_or_add(self, key: str, amount: int = 1, *, ttl: float) -> int:
        value = await self._run_increment(key, amount, _codec.ms(ttl))
        assert value is not None
        return value

    async def forget(self, key: str) -> bool:
        entry = await self.pull_entry(key)
        return entry is not None and entry.is_alive(entry.effective_now(utcnow()))

    def _prefix_pattern(self, prefix: str | None) -> str:
        return f"{self._key_prefix}{'' if prefix is None else _codec.escape_glob(prefix)}*"

    async def forget_if_stale(self, key: str, before_stamp: int) -> bool:
        cut_ep, cut_gen, cut_seq = _scripts.unpack_stamp(before_stamp)
        res = await self._call(
            lambda r: r.eval(
                _scripts._FORGET_BEFORE, 1, self._rkey(key), str(cut_ep), cut_gen, cut_seq
            )
        )
        return bool(int(res))

    async def _scan_delete(self, prefix: str | None, on_batch: Any) -> int:
        pattern = self._prefix_pattern(prefix)

        async def _op(r: Any) -> int:
            deleted, cursor = 0, 0
            while True:
                cursor, batch = await r.scan(cursor=cursor, match=pattern, count=_SCAN_COUNT)
                if batch:
                    deleted += int(await on_batch(r, batch))
                if int(cursor) == 0:
                    break
            return deleted

        return int(await self._call(_op))

    async def flush_if_stale(self, *, prefix: str | None = None, before_stamp: int) -> int:
        cut_ep, cut_gen, cut_seq = _scripts.unpack_stamp(before_stamp)

        async def _on_batch(r: Any, batch: Sequence[Any]) -> int:
            return sum(
                [
                    int(await r.eval(_scripts._FORGET_BEFORE, 1, k, str(cut_ep), cut_gen, cut_seq))
                    for k in batch
                ]
            )

        return await self._scan_delete(prefix, _on_batch)

    async def flush(self, *, prefix: str | None = None) -> int:
        return await self._scan_delete(prefix, lambda r, batch: r.delete(*batch))

    async def prune(self) -> int:
        return 0

    async def aclose(self) -> None:
        await self._pool.aclose()


__all__ = ["RedisCacheStore"]
