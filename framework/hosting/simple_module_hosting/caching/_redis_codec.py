"""Envelope JSON decoding, pattern escaping, and exception mapping for RedisCacheStore."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from simple_module_core.cache._types import CacheDecodeError, StoredEntry

from simple_module_hosting.caching import _redis_scripts as _scripts


def ms(seconds: float) -> int:
    return max(1, int(seconds * 1000))


def escape_glob(value: str) -> str:
    out: list[str] = []
    for ch in value:
        out.append("\\" + ch if ch in "\\*?[]" else ch)
    return "".join(out)


def ts_from_ms(raw: Any, *, field: str) -> datetime:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise CacheDecodeError(f"Malformed Redis cache envelope: invalid {field} timestamp")
    if not math.isfinite(raw):
        raise CacheDecodeError(f"Malformed Redis cache envelope: non-finite {field} timestamp")
    try:
        return datetime.fromtimestamp(float(raw) / 1000.0, tz=UTC)
    except (TypeError, ValueError, OverflowError, OSError) as exc:
        raise CacheDecodeError(f"Malformed Redis cache envelope: {exc}") from exc


def decode_envelope(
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
    expires_at = ts_from_ms(doc["e"], field="e")
    stale_raw = doc.get("s")
    stale_until = ts_from_ms(stale_raw, field="s") if stale_raw is not None else None
    ep_raw, wt_raw = doc.get("ep"), doc.get("wt")
    write_stamp = (
        _scripts.pack_stamp(int(ep_raw), int(doc.get("g") or 0), int(wt_raw))
        if ep_raw is not None and wt_raw is not None
        else None
    )
    return StoredEntry(
        raw=doc["v"],
        expires_at=expires_at,
        stale_until=stale_until,
        observed_at=observed_at,
        observed_mono=observed_mono,
        write_stamp=write_stamp,
    )


def decode_text(item: bytes | str) -> str:
    return item.decode("utf-8") if isinstance(item, bytes) else item


def redis_unavailable_types() -> tuple[type[BaseException], ...]:
    try:
        from redis.exceptions import ConnectionError as RedisConnectionError
        from redis.exceptions import TimeoutError as RedisTimeoutError
    except ImportError:
        return (ConnectionError, TimeoutError, OSError)
    return (RedisConnectionError, RedisTimeoutError, ConnectionError, TimeoutError, OSError)


def build_allowed_args(
    watermarks: Sequence[int], epoch_order: Mapping[int, int]
) -> list[str | int]:
    args: list[str | int] = []
    min_rank: int | None = None
    for wm in watermarks:
        w_ep, w_g, w_s = _scripts.unpack_stamp(wm)
        args.extend((str(w_ep), w_g, w_s))
        if (r := epoch_order.get(w_ep)) is not None:
            min_rank = r if min_rank is None else max(min_rank, r)
    if min_rank is not None:
        for ep, rank in epoch_order.items():
            if rank > min_rank:
                args.extend((str(ep), 0, 0))
    return args


__all__ = [
    "build_allowed_args",
    "decode_envelope",
    "decode_text",
    "escape_glob",
    "ms",
    "redis_unavailable_types",
    "ts_from_ms",
]
