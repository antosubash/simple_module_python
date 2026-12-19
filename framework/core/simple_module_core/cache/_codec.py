"""Typed JSON codec backed by Pydantic ``TypeAdapter`` (never pickle)."""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import lru_cache
from typing import Any
from uuid import UUID

from pydantic import TypeAdapter, ValidationError

from simple_module_core.cache._types import (
    MAX_SAFE_COUNTER,
    MIN_SAFE_COUNTER,
    CacheDecodeError,
)


@lru_cache(maxsize=256)
def _adapter(tp: Any) -> TypeAdapter[Any]:
    return TypeAdapter(tp)


def _json_default(value: Any) -> Any:
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return value.total_seconds()
    if isinstance(value, (UUID, Decimal)):
        return str(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def encode_validated(value: Any, *, as_type: Any = None) -> tuple[Any, str]:
    """Validate *value* against *as_type* (when given) and return ``(validated, json_str)``."""
    if as_type is not None:
        adapter = _adapter(as_type)
        try:
            validated = adapter.validate_python(value)
            return validated, adapter.dump_json(validated).decode("utf-8")
        except (TypeError, ValueError, ValidationError) as exc:
            raise CacheDecodeError(f"Value failed validation for {as_type!r}: {exc}") from exc
    return value, encode_value(value, as_type=None)


def encode_value(value: Any, *, as_type: Any = None) -> str:
    """Serialize *value* as compact UTF-8 JSON without pickle."""
    if as_type is not None:
        _, raw = encode_validated(value, as_type=as_type)
        return raw
    if value is None or isinstance(value, (bool, int, float, str)):
        return json.dumps(value, separators=(",", ":"), allow_nan=False)
    try:
        return _adapter(type(value)).dump_json(value).decode("utf-8")
    except (TypeError, ValueError, ValidationError):
        return json.dumps(value, separators=(",", ":"), allow_nan=False, default=_json_default)


def decode_value(raw: str, *, as_type: Any = None) -> Any:
    """Deserialize *raw* JSON, validating with ``TypeAdapter`` when *as_type* is given."""
    if as_type is None:
        try:
            return json.loads(raw)
        except (TypeError, ValueError, RecursionError) as exc:
            raise CacheDecodeError(f"Cached value is not valid JSON: {exc}") from exc
    try:
        return _adapter(as_type).validate_json(raw)
    except (TypeError, ValueError, ValidationError, RecursionError) as exc:
        raise CacheDecodeError(f"Cached value failed validation for {as_type!r}: {exc}") from exc


def check_counter_range(value: int) -> int:
    """Validate integer counter/amount fits exact 53-bit signed range shared by all stores."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"Counter value must be an int, got {type(value).__name__}")
    if value < MIN_SAFE_COUNTER or value > MAX_SAFE_COUNTER:
        raise OverflowError(
            f"Cache counter value ({value.bit_length()} bits) exceeds exact 53-bit signed range "
            f"[{MIN_SAFE_COUNTER}, {MAX_SAFE_COUNTER}]"
        )
    return value


def parse_counter(raw: str) -> int:
    """Parse a JSON integer counter strictly (rejects bool, float, and strings)."""
    try:
        value = json.loads(raw)
    except (TypeError, ValueError, RecursionError) as exc:
        raise CacheDecodeError(f"Cached counter is not valid JSON integer: {exc}") from exc
    if isinstance(value, bool) or not isinstance(value, int):
        raise CacheDecodeError(f"Cached counter must be an integer, got {type(value).__name__}")
    return check_counter_range(value)


__all__ = [
    "check_counter_range",
    "decode_value",
    "encode_validated",
    "encode_value",
    "parse_counter",
]
