"""Redis :class:`~simple_module_core.cache._types.CacheStore` using lazy ``redis.asyncio``."""

from __future__ import annotations

import json
import math
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from simple_module_core.cache._codec import check_counter_range
from simple_module_core.cache._types import (
    CacheDecodeError,
    CacheUnavailableError,
    StoredEntry,
)
from simple_module_core.runtime.datetimes import utcnow

from simple_module_hosting.caching import _redis_scripts as _scripts
from simple_module_hosting.locking._redis_pool import RedisClientPool

_KEY_PREFIX = "sm:cache:"
_SCAN_COUNT = 200
_MGET_CHUNK = 500


def _ms(seconds: float) -> int:
    return max(1, int(seconds * 1000))


def _escape_glob(value: str) -> str:
    out: list[str] = []
    for ch in value:
        if ch in "\\*?[]":
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def _ts_from_ms(raw: Any, *, field: str) -> datetime:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise CacheDecodeError(f"Malformed Redis cache envelope: invalid {field} timestamp")
    if not math.isfinite(raw):
        raise CacheDecodeError(f"Malformed Redis cache envelope: non-finite {field} timestamp")
    try:
        return datetime.fromtimestamp(float(raw) / 1000.0, tz=UTC)
    except (TypeError, ValueError, OverflowError, OSError) as exc:
        raise CacheDecodeError(f"Malformed Redis cache envelope: {exc}") from exc


def _decode_envelope(
    payload: bytes | str | None,
    *,
    observed_at: datetime | None = None,
    observed_mono: float | None = None,
) -> StoredEntry | None:
    if payload is None or payload is False:
        return None
    if isinstance(payload, bytes):
        try:
            text = payload.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CacheDecodeError(f"Malformed Redis cache envelope: {exc}") from exc
    else:
        text = payload
    try:
        doc = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise CacheDecodeError(f"Malformed Redis cache envelope: {exc}") from exc
    if not isinstance(doc, dict) or "v" not in doc or "e" not in doc:
        raise CacheDecodeError("Malformed Redis cache envelope: missing required fields")
    if not isinstance(doc["v"], str):
        raise CacheDecodeError("Malformed Redis cache envelope: 'v' must be a string")
    expires_at = _ts_from_ms(doc["e"], field="e")
    stale_raw = doc.get("s")
    stale_until = _ts_from_ms(stale_raw, field="s") if stale_raw is not None else None
    return StoredEntry(
        raw=doc["v"],
        expires_at=expires_at,
        stale_until=stale_until,
        observed_at=observed_at,
        observed_mono=observed_mono,
    )


def _decode_text(item: bytes | str) -> str:
    return item.decode("utf-8") if isinstance(item, bytes) else item


def _redis_unavailable_types() -> tuple[type[BaseException], ...]:
    try:
        from redis.exceptions import ConnectionError as RedisConnectionError
        from redis.exceptions import TimeoutError as RedisTimeoutError
    except ImportError:
        return (ConnectionError, TimeoutError, OSError)
    return (RedisConnectionError, RedisTimeoutError, ConnectionError, TimeoutError, OSError)


class RedisCacheStore:
    """Shared cache backed by Redis JSON envelopes under ``sm:cache:``."""

    def __init__(self, url: str, *, factory: Any = None, key_prefix: str = _KEY_PREFIX) -> None:
        self._key_prefix = key_prefix
        self._seq_key = f"__sm_seq__:{key_prefix}"
        self._pool = RedisClientPool(url, factory=factory, socket_timeout=1.0, retry_attempts=0)

    def _rkey(self, key: str) -> str:
        return f"{self._key_prefix}{key}"

    async def acquire_write_stamp(self) -> int:
        """Reserve the next monotonic write stamp from Redis's shared sequence hash."""
        res = await self._call(
            lambda r: r.eval(_scripts._SEQ_NEXT, 2, self._seq_key, self._seq_key)
        )
        gen = int(_decode_text(res[0]))
        seq = int(_decode_text(res[1]))
        return (gen << 53) | (seq & ((1 << 53) - 1))

    def backoff_write_stamp(self, last_stamp: int | None, elapsed_us: int) -> int | None:
        """Keep the last Redis cutoff intact so backoff never overtakes concurrent writers."""
        del elapsed_us
        return last_stamp

    async def _call(self, fn: Any) -> Any:
        try:
            return await fn(self._pool.acquire_client())
        except _redis_unavailable_types() as exc:
            raise CacheUnavailableError("Redis cache store unavailable") from exc

    async def get_entry(self, key: str) -> StoredEntry | None:
        res = await self._call(lambda r: r.eval(_scripts._GET, 1, self._rkey(key)))
        now_ms, raw = res[0], res[1]
        return _decode_envelope(
            raw, observed_at=_ts_from_ms(now_ms, field="TIME"), observed_mono=time.monotonic()
        )

    async def put_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> None:
        stale_ms = _ms(stale_ttl) if stale_ttl is not None else 0
        await self._call(
            lambda r: r.eval(
                _scripts._PUT, 2, self._rkey(key), self._seq_key, raw, _ms(ttl), stale_ms
            )
        )

    async def add_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> bool:
        stale_ms = _ms(stale_ttl) if stale_ttl is not None else 0
        res = await self._call(
            lambda r: r.eval(
                _scripts._ADD, 2, self._rkey(key), self._seq_key, raw, _ms(ttl), stale_ms
            )
        )
        return bool(int(res))

    async def many_entries(self, keys: Sequence[str]) -> dict[str, StoredEntry]:
        if not keys:
            return {}
        out: dict[str, StoredEntry] = {}
        for idx in range(0, len(keys), _MGET_CHUNK):
            chunk = keys[idx : idx + _MGET_CHUNK]
            rkeys = [self._rkey(k) for k in chunk]
            res = await self._call(lambda r, rk=rkeys: r.eval(_scripts._MGET, len(rk), *rk))
            observed_at = _ts_from_ms(res[0], field="TIME")
            observed_mono = time.monotonic()
            for key, raw in zip(chunk, res[1], strict=True):
                entry = _decode_envelope(raw, observed_at=observed_at, observed_mono=observed_mono)
                if entry is not None:
                    out[key] = entry
        return out

    async def put_many_entries(self, items: Mapping[str, str], ttl: float) -> None:
        if not items:
            return
        ttl_ms = _ms(ttl)

        async def _op(r: Any) -> None:
            pipe = r.pipeline(transaction=True)
            for key, raw in items.items():
                pipe.eval(_scripts._PUT, 2, self._rkey(key), self._seq_key, raw, ttl_ms, 0)
            await pipe.execute()

        await self._call(_op)

    async def pull_entry(self, key: str) -> StoredEntry | None:
        res = await self._call(lambda r: r.eval(_scripts._PULL, 1, self._rkey(key)))
        now_ms, raw = res[0], res[1]
        if raw is None or raw is False:
            return None
        return _decode_envelope(
            raw, observed_at=_ts_from_ms(now_ms, field="TIME"), observed_mono=time.monotonic()
        )

    async def touch(self, key: str, ttl: float) -> bool:
        res = await self._call(
            lambda r: r.eval(_scripts._TOUCH, 2, self._rkey(key), self._seq_key, _ms(ttl))
        )
        return bool(int(res))

    async def _run_increment(self, key: str, amount: int, ttl_ms: int) -> int | None:
        check_counter_range(amount)
        res = await self._call(
            lambda r: r.eval(_scripts._INCREMENT, 2, self._rkey(key), self._seq_key, amount, ttl_ms)
        )
        status = _decode_text(res[0])
        if status == "NIL":
            return None
        if status == "ERR_DECODE":
            raise CacheDecodeError("Cached counter must be a JSON integer")
        if status == "ERR_OVERFLOW":
            raise OverflowError("Cache counter value exceeds exact 53-bit signed range")
        return int(_decode_text(res[1]))

    async def increment(self, key: str, amount: int = 1) -> int | None:
        return await self._run_increment(key, amount, 0)

    async def increment_or_add(self, key: str, amount: int = 1, *, ttl: float) -> int:
        value = await self._run_increment(key, amount, _ms(ttl))
        assert value is not None
        return value

    async def forget(self, key: str) -> bool:
        entry = await self.pull_entry(key)
        return entry is not None and entry.is_alive(entry.effective_now(utcnow()))

    async def forget_if_stale(self, key: str, before_stamp: int) -> bool:
        cut_gen, cut_seq = before_stamp >> 53, before_stamp & ((1 << 53) - 1)
        res = await self._call(
            lambda r: r.eval(_scripts._FORGET_BEFORE, 1, self._rkey(key), cut_gen, cut_seq)
        )
        return bool(int(res))

    async def flush_if_stale(self, *, prefix: str | None = None, before_stamp: int) -> int:
        pattern = (
            f"{self._key_prefix}*"
            if prefix is None
            else f"{self._key_prefix}{_escape_glob(prefix)}*"
        )
        cut_gen, cut_seq = before_stamp >> 53, before_stamp & ((1 << 53) - 1)

        async def _op(r: Any) -> int:
            deleted = 0
            cursor: int | str = 0
            while True:
                cursor, batch = await r.scan(cursor=cursor, match=pattern, count=_SCAN_COUNT)
                for raw_key in batch:
                    deleted += int(
                        await r.eval(_scripts._FORGET_BEFORE, 1, raw_key, cut_gen, cut_seq)
                    )
                if int(cursor) == 0:
                    break
            return deleted

        return int(await self._call(_op))

    async def flush(self, *, prefix: str | None = None) -> int:
        pattern = (
            f"{self._key_prefix}*"
            if prefix is None
            else f"{self._key_prefix}{_escape_glob(prefix)}*"
        )

        async def _op(r: Any) -> int:
            deleted = 0
            cursor: int | str = 0
            while True:
                cursor, batch = await r.scan(cursor=cursor, match=pattern, count=_SCAN_COUNT)
                if batch:
                    deleted += int(await r.delete(*batch))
                if int(cursor) == 0:
                    break
            return deleted

        return int(await self._call(_op))

    async def prune(self) -> int:
        return 0

    async def aclose(self) -> None:
        await self._pool.aclose()


__all__ = ["RedisCacheStore"]
