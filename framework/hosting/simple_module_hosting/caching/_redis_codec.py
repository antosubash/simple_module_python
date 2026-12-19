"""Envelope JSON decoding, pattern escaping, and exception mapping for RedisCacheStore."""

from __future__ import annotations

import json
import math
import time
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
    try:
        if not math.isfinite(raw):
            raise CacheDecodeError(f"Malformed Redis cache envelope: non-finite {field} timestamp")
        return datetime.fromtimestamp(float(raw) / 1000.0, tz=UTC)
    except (TypeError, ValueError, OverflowError, OSError) as exc:
        raise CacheDecodeError(f"Malformed Redis cache envelope: {exc}") from exc


def _parse_stamp_int(raw: Any, *, field: str, max_value: int | None = None) -> int:
    if isinstance(raw, bool):
        raise CacheDecodeError(f"Malformed Redis cache stamp: invalid boolean {field}")
    if isinstance(raw, float):
        try:
            if not math.isfinite(raw) or not raw.is_integer():
                raise CacheDecodeError(f"Malformed Redis cache stamp: invalid float {field}")
        except OverflowError as exc:
            raise CacheDecodeError(f"Malformed Redis cache stamp: {exc}") from exc
    elif isinstance(raw, str):
        if not raw.isascii() or not raw.isdigit():
            raise CacheDecodeError(f"Malformed Redis cache stamp: invalid {field} digits")
    elif not isinstance(raw, int):
        raise CacheDecodeError(f"Malformed Redis cache stamp: invalid {field} type")
    try:
        val = int(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise CacheDecodeError(f"Malformed Redis cache stamp: {exc}") from exc
    if val < 0 or (max_value is not None and val > max_value):
        raise CacheDecodeError(f"Malformed Redis cache stamp: {field} out of range")
    return val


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
    except (TypeError, ValueError, RecursionError) as exc:
        raise CacheDecodeError(f"Malformed Redis cache envelope: {exc}") from exc
    if not isinstance(doc, dict) or "v" not in doc or "e" not in doc:
        raise CacheDecodeError("Malformed Redis cache envelope: missing required fields")
    if not isinstance(doc["v"], str):
        raise CacheDecodeError("Malformed Redis cache envelope: 'v' must be a string")
    expires_at = ts_from_ms(doc["e"], field="e")
    stale_raw = doc.get("s")
    stale_until = ts_from_ms(stale_raw, field="s") if stale_raw is not None else None
    ep_raw, g_raw, wt_raw = doc.get("ep"), doc.get("g"), doc.get("wt")
    write_stamp: int | None = None
    if ep_raw is not None or g_raw is not None or wt_raw is not None:
        if ep_raw is None or wt_raw is None:
            raise CacheDecodeError("Malformed Redis cache stamp: incomplete stamp fields")
        ep = _parse_stamp_int(ep_raw, field="ep")
        gen = _parse_stamp_int(
            0 if g_raw is None else g_raw, field="g", max_value=_scripts._GEN_MASK
        )
        wt = _parse_stamp_int(wt_raw, field="wt", max_value=_scripts._MAX_SEQ)
        write_stamp = pack_stamp(ep, gen, wt)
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


def decode_entry_at(raw: Any, now_ms: Any) -> StoredEntry | None:
    if raw is None or raw is False:
        return None
    return decode_envelope(
        raw, observed_at=ts_from_ms(now_ms, field="TIME"), observed_mono=time.monotonic()
    )


async def scan_delete(call: Any, pattern: str, count: int, on_batch: Any) -> int:
    async def _op(r: Any) -> int:
        deleted, cursor = 0, 0
        while True:
            cursor, batch = await r.scan(cursor=cursor, match=pattern, count=count)
            if batch:
                deleted += int(await on_batch(r, batch))
            if int(cursor) == 0:
                break
        return deleted

    return int(await call(_op))


async def fetch_many_entries(
    call: Any, keys: Sequence[str], rkey_fn: Any, chunk_size: int
) -> dict[str, StoredEntry]:
    if not keys:
        return {}
    out: dict[str, StoredEntry] = {}
    for idx in range(0, len(keys), chunk_size):
        chunk = keys[idx : idx + chunk_size]
        rkeys = [rkey_fn(k) for k in chunk]
        res = await call(lambda r, rk=rkeys: r.eval(_scripts._MGET, len(rk), *rk))
        observed_at = ts_from_ms(res[0], field="TIME")
        observed_mono = time.monotonic()
        for key, raw in zip(chunk, res[1], strict=True):
            entry = decode_envelope(raw, observed_at=observed_at, observed_mono=observed_mono)
            if entry is not None:
                out[key] = entry
    return out


def decode_increment_status(res: Sequence[Any]) -> int | None:
    status = decode_text(res[0])
    if status == "NIL":
        return None
    if status == "ERR_DECODE":
        raise CacheDecodeError("Cached counter must be a JSON integer")
    if status == "ERR_OVERFLOW":
        raise OverflowError("Cache counter value exceeds exact 53-bit signed range")
    return int(decode_text(res[1]))


def check_forget_status(res: Any, cut_ep: int, epoch_order: Mapping[int, int]) -> tuple[bool, bool]:
    if isinstance(res, (list, tuple)):
        code = int(res[0])
        if code >= 0:
            return (code > 0), False
        if len(res) > 1 and res[1]:
            try:
                d_rank = epoch_order.get(int(decode_text(res[1])))
            except (UnicodeDecodeError, TypeError, ValueError):
                return False, True
            w_rank = epoch_order.get(cut_ep)
            if d_rank is not None and w_rank is not None and d_rank > w_rank:
                return False, False
        return False, True
    return bool(int(res)), False


async def scan_forget_checked(
    call: Any,
    pattern: str,
    count: int,
    before_stamp: int,
    check_fn: Any,
) -> tuple[int, bool]:
    cut_ep, cut_gen, cut_seq = unpack_stamp(before_stamp)
    unresolved = False

    async def _on_batch(r: Any, batch: Sequence[Any]) -> int:
        nonlocal unresolved
        deleted = 0
        for k in batch:
            res = await r.eval(_scripts._FORGET_BEFORE_CHECKED, 1, k, str(cut_ep), cut_gen, cut_seq)
            hit, bad = check_fn(res, cut_ep)
            deleted += int(hit)
            unresolved = unresolved or bad
        return deleted

    return await scan_delete(call, pattern, count, _on_batch), unresolved


def build_allowed_args(
    watermarks: Sequence[int], epoch_order: Mapping[int, int]
) -> list[str | int]:
    args: list[str | int] = []
    min_rank: int | None = None
    for wm in watermarks:
        w_ep, w_g, w_s = unpack_stamp(wm)
        args.extend((str(w_ep), w_g, w_s))
        if (r := epoch_order.get(w_ep)) is not None:
            min_rank = r if min_rank is None else max(min_rank, r)
    if min_rank is not None:
        for ep, rank in epoch_order.items():
            if rank > min_rank:
                args.extend((str(ep), 0, 0))
    return args


def pack_stamp(ep: int, gen: int, seq: int) -> int:
    s_bits, g_bits = _scripts._SEQ_BITS, _scripts._GEN_BITS
    return (
        (ep << (s_bits + g_bits))
        | ((gen & _scripts._GEN_MASK) << s_bits)
        | (seq & _scripts._SEQ_MASK)
    )


def unpack_stamp(stamp: int) -> tuple[int, int, int]:
    ep = stamp >> (_scripts._SEQ_BITS + _scripts._GEN_BITS)
    gen = (stamp >> _scripts._SEQ_BITS) & _scripts._GEN_MASK
    return ep, gen, stamp & _scripts._SEQ_MASK


def next_backoff_stamp(stamp: int) -> int:
    ep, gen, seq = unpack_stamp(stamp)
    return pack_stamp(ep, gen, seq + 1) if seq < _scripts._MAX_SEQ else pack_stamp(ep, gen + 1, 1)


__all__ = [
    "build_allowed_args",
    "check_forget_status",
    "decode_entry_at",
    "decode_envelope",
    "decode_increment_status",
    "decode_text",
    "escape_glob",
    "fetch_many_entries",
    "ms",
    "next_backoff_stamp",
    "pack_stamp",
    "redis_unavailable_types",
    "scan_delete",
    "scan_forget_checked",
    "ts_from_ms",
    "unpack_stamp",
]
