"""Redis :class:`~simple_module_core.cache._types.CacheStore` using lazy ``redis.asyncio``."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from simple_module_core.cache._types import CacheDecodeError, CacheUnavailableError, StoredEntry
from simple_module_core.runtime.datetimes import utcnow

from simple_module_hosting.caching import _redis_scripts as _scripts
from simple_module_hosting.caching._redis_client import RedisClientPool

_KEY_PREFIX = "sm:cache:"
_SCAN_COUNT = 200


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


def _decode_envelope(payload: bytes | str | None) -> StoredEntry | None:
    if payload is None:
        return None
    text = payload.decode("utf-8") if isinstance(payload, bytes) else payload
    try:
        doc = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise CacheDecodeError(f"Malformed Redis cache envelope: {exc}") from exc
    if not isinstance(doc, dict) or "v" not in doc or "e" not in doc:
        raise CacheDecodeError("Malformed Redis cache envelope: missing required fields")
    expires_at = datetime.fromtimestamp(float(doc["e"]) / 1000.0, tz=UTC)
    stale_raw = doc.get("s")
    stale_until = datetime.fromtimestamp(float(stale_raw) / 1000.0, tz=UTC) if stale_raw else None
    return StoredEntry(raw=str(doc["v"]), expires_at=expires_at, stale_until=stale_until)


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
        self._url = url
        self._key_prefix = key_prefix
        self._pool = RedisClientPool(url, factory=factory)

    def _rkey(self, key: str) -> str:
        return f"{self._key_prefix}{key}"

    async def _call(self, fn: Any) -> Any:
        try:
            return await fn(self._pool.acquire())
        except _redis_unavailable_types() as exc:
            raise CacheUnavailableError("Redis cache store unavailable") from exc

    async def get_entry(self, key: str) -> StoredEntry | None:
        raw = await self._call(lambda r: r.get(self._rkey(key)))
        return _decode_envelope(raw)

    async def put_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> None:
        stale_ms = _ms(stale_ttl) if stale_ttl is not None else 0
        await self._call(
            lambda r: r.eval(_scripts._PUT, 1, self._rkey(key), raw, _ms(ttl), stale_ms)
        )

    async def add_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> bool:
        stale_ms = _ms(stale_ttl) if stale_ttl is not None else 0
        res = await self._call(
            lambda r: r.eval(_scripts._ADD, 1, self._rkey(key), raw, _ms(ttl), stale_ms)
        )
        return bool(int(res))

    async def many_entries(self, keys: Sequence[str]) -> dict[str, StoredEntry]:
        if not keys:
            return {}
        rkeys = [self._rkey(k) for k in keys]
        values = await self._call(lambda r: r.mget(rkeys))
        out: dict[str, StoredEntry] = {}
        for key, raw in zip(keys, values, strict=True):
            entry = _decode_envelope(raw)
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
                pipe.eval(_scripts._PUT, 1, self._rkey(key), raw, ttl_ms, 0)
            await pipe.execute()

        await self._call(_op)

    async def pull_entry(self, key: str) -> StoredEntry | None:
        raw = await self._call(lambda r: r.eval(_scripts._PULL, 1, self._rkey(key)))
        if raw is None or raw is False:
            return None
        return _decode_envelope(raw)

    async def touch(self, key: str, ttl: float) -> bool:
        res = await self._call(lambda r: r.eval(_scripts._TOUCH, 1, self._rkey(key), _ms(ttl)))
        return bool(int(res))

    async def _run_increment(self, key: str, amount: int, ttl_ms: int) -> int | None:
        res = await self._call(
            lambda r: r.eval(_scripts._INCREMENT, 1, self._rkey(key), amount, ttl_ms)
        )
        status = _decode_text(res[0])
        if status == "NIL":
            return None
        if status == "ERR_DECODE":
            raise CacheDecodeError("Cached counter must be a JSON integer")
        return int(_decode_text(res[1]))

    async def increment(self, key: str, amount: int = 1) -> int | None:
        return await self._run_increment(key, amount, 0)

    async def increment_or_add(self, key: str, amount: int = 1, *, ttl: float) -> int:
        value = await self._run_increment(key, amount, _ms(ttl))
        assert value is not None
        return value

    async def forget(self, key: str) -> bool:
        entry = await self.pull_entry(key)
        return entry is not None and entry.is_alive(utcnow())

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
