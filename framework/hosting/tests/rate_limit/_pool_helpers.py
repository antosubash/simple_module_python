"""Shared helpers for rate-limit tests."""

from __future__ import annotations

import inspect
from typing import Any


async def checkout_pool_connection(pool: Any) -> Any:
    """Acquire one connection on both redis-py 5.0 (required arg) and 5.3+ (no-arg)."""
    first = next(iter(inspect.signature(pool.get_connection).parameters.values()), None)
    if first is not None and first.default is inspect.Parameter.empty:
        return await pool.get_connection("EVAL")
    return await pool.get_connection()
