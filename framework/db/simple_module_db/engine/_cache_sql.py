"""Dialect helpers for :mod:`simple_module_db.engine.cache`."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any, Final

from simple_module_core.runtime.datetimes import Clock, is_clock_overridden, utcnow
from sqlalchemy import func, select, text
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncConnection

_SQLITE_NOW: Final = text("strftime('%Y-%m-%d %H:%M:%f', 'now')")
_SQLITE_WRITE_LOCK: Final = text("UPDATE sm_cache SET expires_at = expires_at WHERE 1 = 0")


def escape_like(value: str, escape_char: str = "\\") -> str:
    """Escape LIKE wildcards so prefix flushes match literally."""
    return (
        value.replace(escape_char, escape_char * 2)
        .replace("%", f"{escape_char}%")
        .replace("_", f"{escape_char}_")
    )


def insert_for_dialect(table: Any, dialect: str) -> Any:
    if dialect == "postgresql":
        return postgresql.insert(table)
    if dialect == "sqlite":
        return sqlite.insert(table)
    raise NotImplementedError(f"sm_cache supports postgresql and sqlite, not {dialect}")


async def resolve_now(conn: AsyncConnection, explicit_clock: Clock | None) -> datetime:
    """Use explicit clock or ``utcnow()`` when overridden; otherwise the DB clock."""
    if explicit_clock is not None:
        value = explicit_clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("DbCacheStore clock must return a timezone-aware datetime")
        return value.astimezone(UTC)
    if is_clock_overridden():
        return utcnow()
    if conn.dialect.name == "sqlite":
        raw = (await conn.execute(select(_SQLITE_NOW))).scalar_one()
        return datetime.fromisoformat(raw).replace(tzinfo=UTC)
    value = (await conn.execute(select(func.clock_timestamp()))).scalar_one()
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def should_prune(
    last_prune: float | None, prune_interval: float | None, now_mono: float | None = None
) -> tuple[bool, float]:
    current = time.monotonic() if now_mono is None else now_mono
    if prune_interval is None:
        return False, last_prune or 0.0
    if last_prune is None or (current - last_prune) >= prune_interval:
        return True, current
    return False, last_prune


__all__ = [
    "_SQLITE_WRITE_LOCK",
    "escape_like",
    "insert_for_dialect",
    "resolve_now",
    "should_prune",
]
