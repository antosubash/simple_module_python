"""Redis :class:`~simple_module_core.cache._types.CacheStore` using lazy ``redis.asyncio``."""

from __future__ import annotations

import threading
import time
from collections.abc import Mapping, Sequence
from typing import Any

from simple_module_core.cache._codec import check_counter_range
from simple_module_core.cache._coord import register_fork_reset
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
        self._state_lock = threading.Lock()
        self._last_write: tuple[int, int] | None = None
        self._active_ep: int | None = None
        self._epoch_ver = 0
        self._epoch_order: dict[int, int] = {}
        self._checked_epochs: set[int] = set()
        register_fork_reset(self)

    def _reset_forked(self) -> None:
        self._state_lock = threading.Lock()

    def _rkey(self, key: str) -> str:
        return f"{self._key_prefix}{key}"

    async def _current_ep(self) -> int | None:
        raw = await self._call(lambda r: r.eval(_scripts._CURRENT_EP, 1, self._seq_key))
        return None if raw is None or raw is False else int(_codec.decode_text(raw))

    def _promote_epoch_locked(self, ep_int: int) -> None:
        if ep_int not in self._epoch_order:
            self._epoch_order[ep_int] = len(self._epoch_order) + 1
        self._active_ep = ep_int
        self._epoch_ver += 1

    def _is_after_or_equal_locked(self, entry_stamp: int | None, watermark: int) -> bool:
        if entry_stamp is None:
            return False
        e_ep, e_g, e_s = _scripts.unpack_stamp(entry_stamp)
        w_ep, w_g, w_s = _scripts.unpack_stamp(watermark)
        if e_ep == w_ep:
            return (e_g, e_s) >= (w_g, w_s)
        e_rank, w_rank = self._epoch_order.get(e_ep), self._epoch_order.get(w_ep)
        return e_rank is not None and w_rank is not None and e_rank > w_rank

    def _update_last_write_locked(self, stamp: int) -> None:
        if self._last_write is None or self._is_after_or_equal_locked(stamp, self._last_write[0]):
            self._last_write = (stamp, time.monotonic_ns() // 1000)

    async def _record_parts(
        self, ep: Any, gen: Any, wt: Any, *, raise_on_fail: bool = False
    ) -> int:
        ep_int = int(_codec.decode_text(ep))
        stamp = _scripts.pack_stamp(
            ep_int, int(_codec.decode_text(gen)), int(_codec.decode_text(wt))
        )
        while True:
            with self._state_lock:
                if self._active_ep is None:
                    self._promote_epoch_locked(ep_int)
                    self._update_last_write_locked(stamp)
                    return stamp
                if ep_int == self._active_ep:
                    self._update_last_write_locked(stamp)
                    return stamp
                ver = self._epoch_ver
            try:
                live_ep = await self._current_ep()
            except CacheUnavailableError:
                if raise_on_fail:
                    raise
                return stamp
            with self._state_lock:
                if self._epoch_ver != ver:
                    continue
                if live_ep != ep_int:
                    return stamp
                self._promote_epoch_locked(ep_int)
                self._update_last_write_locked(stamp)
                return stamp

    def last_write_stamp_info(self) -> tuple[int, int] | None:
        with self._state_lock:
            return self._last_write

    async def acquire_write_stamp(self) -> int:
        """Reserve the next monotonic write stamp from Redis's shared sequence hash."""
        for _ in range(8):
            res = await self._call(
                lambda r: r.eval(_scripts._SEQ_NEXT, 2, self._seq_key, self._seq_key)
            )
            stamp = await self._record_parts(res[0], res[1], res[2], raise_on_fail=True)
            ep = _scripts.unpack_stamp(stamp)[0]
            with self._state_lock:
                if ep in self._epoch_order:
                    return stamp
        raise CacheUnavailableError("Redis cache epoch changed concurrently during reservation")

    @staticmethod
    def same_epoch(a: int, b: int) -> bool:
        return _scripts.unpack_stamp(a)[0] == _scripts.unpack_stamp(b)[0]

    def backoff_write_stamp(self, last_stamp: int | None, elapsed_us: int) -> int | None:
        """Advance past the last observed Redis write without overtaking newer writes."""
        del elapsed_us
        return None if last_stamp is None else _scripts.next_backoff_stamp(last_stamp)

    def is_stamp_after_or_equal(self, entry_stamp: int | None, watermark: int) -> bool:
        with self._state_lock:
            return self._is_after_or_equal_locked(entry_stamp, watermark)

    async def refresh_epoch_for_stamp(self, entry_stamp: int | None) -> None:
        if entry_stamp is None:
            return
        ep, _, _ = _scripts.unpack_stamp(entry_stamp)
        with self._state_lock:
            unknown = ep not in self._epoch_order and ep not in self._checked_epochs
        if unknown:
            await self.acquire_write_stamp()
            with self._state_lock:
                if ep not in self._epoch_order:
                    self._checked_epochs.add(ep)

    async def forget_unless_allowed(self, key: str, watermarks: Sequence[int]) -> bool:
        with self._state_lock:
            order = dict(self._epoch_order)
        args = _codec.build_allowed_args(watermarks, order)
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

    async def _maybe_record(self, res: Any, start: int = 1) -> None:
        if isinstance(res, (list, tuple)) and len(res) >= start + 3:
            await self._record_parts(res[start], res[start + 1], res[start + 2])

    async def get_entry(self, key: str) -> StoredEntry | None:
        res = await self._call(lambda r: r.eval(_scripts._GET, 1, self._rkey(key)))
        return _codec.decode_entry_at(res[1], res[0])

    async def _write_entry(
        self, script: str, key: str, raw: str, ttl: float, stale_ttl: float | None
    ) -> Any:
        stale_ms = _codec.ms(stale_ttl) if stale_ttl is not None else 0
        return await self._call(
            lambda r: r.eval(
                script, 2, self._rkey(key), self._seq_key, raw, _codec.ms(ttl), stale_ms
            )
        )

    async def put_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> None:
        await self._maybe_record(await self._write_entry(_scripts._PUT, key, raw, ttl, stale_ttl))

    async def add_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> bool:
        res = await self._write_entry(_scripts._ADD, key, raw, ttl, stale_ttl)
        ok = bool(int(res[0] if isinstance(res, (list, tuple)) else res))
        if ok:
            await self._maybe_record(res)
        return ok

    async def many_entries(self, keys: Sequence[str]) -> dict[str, StoredEntry]:
        return await _codec.fetch_many_entries(self._call, keys, self._rkey, _MGET_CHUNK)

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
        if results:
            await self._maybe_record(results[-1])

    async def pull_entry(self, key: str) -> StoredEntry | None:
        res = await self._call(lambda r: r.eval(_scripts._PULL, 1, self._rkey(key)))
        return _codec.decode_entry_at(res[1], res[0])

    async def touch(self, key: str, ttl: float) -> bool:
        res = await self._call(
            lambda r: r.eval(_scripts._TOUCH, 2, self._rkey(key), self._seq_key, _codec.ms(ttl))
        )
        ok = bool(int(res[0] if isinstance(res, (list, tuple)) else res))
        if ok:
            await self._maybe_record(res)
        return ok

    async def _run_increment(self, key: str, amount: int, ttl_ms: int) -> int | None:
        check_counter_range(amount)
        res = await self._call(
            lambda r: r.eval(_scripts._INCREMENT, 2, self._rkey(key), self._seq_key, amount, ttl_ms)
        )
        value = _codec.decode_increment_status(res)
        if value is not None:
            await self._maybe_record(res, start=2)
        return value

    async def increment(self, key: str, amount: int = 1) -> int | None:
        return await self._run_increment(key, amount, 0)

    async def increment_or_add(self, key: str, amount: int = 1, *, ttl: float) -> int:
        value = await self._run_increment(key, amount, _codec.ms(ttl))
        assert value is not None
        return value

    async def forget(self, key: str) -> bool:
        res = await self._call(lambda r: r.eval(_scripts._PULL, 1, self._rkey(key)))
        try:
            entry = _codec.decode_entry_at(res[1], res[0])
        except CacheDecodeError:
            return res[1] is not None and res[1] is not False
        return entry is not None and entry.is_alive(entry.effective_now(utcnow()))

    def _prefix_pattern(self, prefix: str | None) -> str:
        return f"{self._key_prefix}{'' if prefix is None else _codec.escape_glob(prefix)}*"

    def _check_forget_status(self, res: Any, cut_ep: int) -> tuple[bool, bool]:
        with self._state_lock:
            return _codec.check_forget_status(res, cut_ep, self._epoch_order)

    async def forget_if_stale_checked(self, key: str, before_stamp: int) -> tuple[bool, bool]:
        cut_ep, cut_gen, cut_seq = _scripts.unpack_stamp(before_stamp)
        res = await self._call(
            lambda r: r.eval(
                _scripts._FORGET_BEFORE_CHECKED, 1, self._rkey(key), str(cut_ep), cut_gen, cut_seq
            )
        )
        return self._check_forget_status(res, cut_ep)

    async def forget_if_stale(self, key: str, before_stamp: int) -> bool:
        return (await self.forget_if_stale_checked(key, before_stamp))[0]

    async def flush_if_stale_checked(
        self, *, prefix: str | None = None, before_stamp: int
    ) -> tuple[int, bool]:
        return await _codec.scan_forget_checked(
            self._call,
            self._prefix_pattern(prefix),
            _SCAN_COUNT,
            before_stamp,
            self._check_forget_status,
        )

    async def flush_if_stale(self, *, prefix: str | None = None, before_stamp: int) -> int:
        return (await self.flush_if_stale_checked(prefix=prefix, before_stamp=before_stamp))[0]

    async def flush(self, *, prefix: str | None = None) -> int:
        return await _codec.scan_delete(
            self._call, self._prefix_pattern(prefix), _SCAN_COUNT, lambda r, b: r.delete(*b)
        )

    async def prune(self) -> int:
        return 0

    async def aclose(self) -> None:
        await self._pool.aclose()


__all__ = ["RedisCacheStore"]
