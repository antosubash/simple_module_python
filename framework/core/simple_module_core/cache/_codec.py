"""Typed JSON codec backed by Pydantic ``TypeAdapter`` (never pickle)."""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import lru_cache
from typing import Any
from uuid import UUID

from pydantic import TypeAdapter, ValidationError

from simple_module_core.cache._types import CacheDecodeError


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


def encode_value(value: Any, *, as_type: Any = None) -> str:
    """Serialize *value* as compact UTF-8 JSON without pickle."""
    if as_type is not None:
        return _adapter(as_type).dump_json(value).decode("utf-8")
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
        except (TypeError, ValueError) as exc:
            raise CacheDecodeError(f"Cached value is not valid JSON: {exc}") from exc
    try:
        return _adapter(as_type).validate_json(raw)
    except (TypeError, ValueError, ValidationError) as exc:
        raise CacheDecodeError(f"Cached value failed validation for {as_type!r}: {exc}") from exc


def parse_counter(raw: str) -> int:
    """Parse a JSON integer counter strictly (rejects bool, float, and strings)."""
    try:
        value = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise CacheDecodeError(f"Cached counter is not valid JSON integer: {exc}") from exc
    if isinstance(value, bool) or not isinstance(value, int):
        raise CacheDecodeError(f"Cached counter must be an integer, got {type(value).__name__}")
    return value


__all__ = ["decode_value", "encode_value", "parse_counter"]
