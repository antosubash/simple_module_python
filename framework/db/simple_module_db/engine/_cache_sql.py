"""Dialect, transaction, and SQL helpers for :mod:`simple_module_db.engine.cache`."""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import AsyncGenerator, Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from simple_module_core.cache._codec import check_counter_range, parse_counter
from simple_module_core.cache._types import (
    CacheUnavailableError,
    StoredEntry,
    next_local_stamp,
)
from simple_module_core.runtime.datetimes import Clock, aware, is_clock_overridden, utcnow
from sqlalchemy import func, or_, select, text, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from simple_module_db.engine.leases import _is_unavailable_error

_SQLITE_NOW: Final = text("strftime('%Y-%m-%d %H:%M:%f', 'now')")
_PG_STAMP: Final = text("CAST(EXTRACT(EPOCH FROM clock_timestamp()) * 1000000 AS BIGINT)")
_SQLITE_WRITE_LOCK: Final = text("UPDATE sm_cache SET expires_at = expires_at WHERE 1 = 0")


_DIALECT_INSERTS = {"postgresql": postgresql.insert, "sqlite": sqlite.insert}


def insert_for_dialect(table: Any, dialect: str) -> Any:
    builder = _DIALECT_INSERTS.get(dialect)
    if builder is None:
        raise NotImplementedError(f"sm_cache supports postgresql and sqlite, not {dialect}")
    return builder(table)


async def resolve_now(
    conn: AsyncConnection, explicit_clock: Clock | None
) -> tuple[datetime, float | None]:
    """Return ``(now, monotonic_stamp)`` from explicit clock, TestClock override, or DB."""
    if explicit_clock is not None:
        value = explicit_clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("DbCacheStore clock must return a timezone-aware datetime")
        return value.astimezone(UTC), None
    if is_clock_overridden():
        return utcnow(), None
    mono = time.monotonic()
    if conn.dialect.name == "sqlite":
        raw = (await conn.execute(select(_SQLITE_NOW))).scalar_one()
        return datetime.fromisoformat(raw).replace(tzinfo=UTC), mono
    value = (await conn.execute(select(func.clock_timestamp()))).scalar_one()
    return (value if value.tzinfo else value.replace(tzinfo=UTC)), mono


def should_prune(last_prune: float | None, prune_interval: float | None) -> tuple[bool, float]:
    if prune_interval is None:
        return False, last_prune or 0.0
    current = time.monotonic()
    due = last_prune is None or (current - last_prune) >= prune_interval
    return (True, current) if due else (False, last_prune)


def alive_filter(table: Any, now: datetime) -> Any:
    return or_(table.c.expires_at > now, table.c.stale_until > now)


def row_to_entry(
    row: Any, *, observed_at: datetime | None = None, observed_mono: float | None = None
) -> StoredEntry:
    return StoredEntry(
        raw=row.value,
        expires_at=aware(row.expires_at),
        stale_until=aware(row.stale_until) if row.stale_until is not None else None,
        observed_at=observed_at,
        observed_mono=observed_mono,
        write_stamp=getattr(row, "written_at", None),
    )


async def upsert_rows(conn: AsyncConnection, table: Any, rows: Sequence[dict[str, Any]]) -> None:
    ins = insert_for_dialect(table, conn.dialect.name)
    await conn.execute(
        ins.on_conflict_do_update(
            index_elements=[table.c.key],
            set_={
                c: getattr(ins.excluded, c)
                for c in ("value", "expires_at", "stale_until", "written_at")
            },
        ),
        list(rows),
    )


async def db_write_stamp(conn: AsyncConnection) -> int:
    """Return a write stamp in the backend's domain (Postgres clock or local sequence)."""
    if conn.dialect.name == "postgresql":
        return int((await conn.execute(select(_PG_STAMP))).scalar_one())
    return next_local_stamp()


async def touch_cache_row(
    conn: AsyncConnection,
    table: Any,
    key: str,
    ttl: float,
    now: datetime,
    *,
    sqlite_mode: bool,
    clock: Clock | None,
    stamp_out: list[int] | None = None,
) -> bool:
    stmt = select(table.c.expires_at, table.c.stale_until).where(
        table.c.key == key, table.c.expires_at > now
    )
    if not sqlite_mode:
        stmt = stmt.with_for_update()
    row = (await conn.execute(stmt)).first()
    if row is None:
        return False
    if not sqlite_mode:
        now, _ = await resolve_now(conn, clock)
    if aware(row.expires_at) <= now:
        return False
    new_expires = now + timedelta(seconds=ttl)
    new_stale = max(new_expires, aware(row.stale_until)) if row.stale_until is not None else None
    stamp = await db_write_stamp(conn)
    upd = (
        update(table)
        .where(table.c.key == key)
        .values(expires_at=new_expires, stale_until=new_stale, written_at=stamp)
    )
    updated = (await conn.execute(upd)).rowcount == 1
    if updated and stamp_out is not None:
        stamp_out.append(stamp)
    return updated


async def increment_cache_row(
    conn: AsyncConnection,
    table: Any,
    key: str,
    amount: int,
    now: datetime,
    ttl: float | None,
    *,
    sqlite_mode: bool,
    clock: Clock | None,
    stamp_out: list[int] | None = None,
) -> int | None:
    for _ in range(3):
        stamp = await db_write_stamp(conn)
        if ttl is not None:
            ins = insert_for_dialect(table, conn.dialect.name).values(
                key=key,
                value=json.dumps(amount),
                expires_at=now + timedelta(seconds=ttl),
                stale_until=None,
                written_at=stamp,
            )
            if (await conn.execute(ins.on_conflict_do_nothing())).rowcount == 1:
                if stamp_out is not None:
                    stamp_out.append(stamp)
                return amount
        stmt = select(table.c.value, table.c.expires_at).where(table.c.key == key)
        if not sqlite_mode:
            stmt = stmt.with_for_update()
        row = (await conn.execute(stmt)).first()
        if row is None:
            if ttl is None:
                return None
            continue
        if not sqlite_mode:
            now, _ = await resolve_now(conn, clock)
            stamp = await db_write_stamp(conn)
        if aware(row.expires_at) <= now:
            if ttl is None:
                return None
            await conn.execute(
                update(table)
                .where(table.c.key == key)
                .values(
                    value=json.dumps(amount),
                    expires_at=now + timedelta(seconds=ttl),
                    stale_until=None,
                    written_at=stamp,
                )
            )
            if stamp_out is not None:
                stamp_out.append(stamp)
            return amount
        updated = check_counter_range(parse_counter(row.value) + amount)
        await conn.execute(
            update(table)
            .where(table.c.key == key)
            .values(value=json.dumps(updated), written_at=stamp)
        )
        if stamp_out is not None:
            stamp_out.append(stamp)
        return updated
    raise CacheUnavailableError("Concurrent prune prevented cache counter increment")


@contextlib.asynccontextmanager
async def cache_tx(
    engine: AsyncEngine,
    *,
    sqlite_mode: bool,
    isolated_static: bool,
    table: Any,
    schema_ready: list[bool],
    guard: Callable[[], contextlib.AbstractAsyncContextManager[Any]],
    clock: Clock | None,
    write: bool = False,
    snapshot: bool = False,
) -> AsyncGenerator[tuple[AsyncConnection, datetime, float | None]]:
    """Open an isolation-safe DB connection/transaction for cache reads and writes."""
    try:
        if isolated_static and not schema_ready[0]:
            async with guard(), engine.begin() as init_conn:
                await init_conn.run_sync(lambda sync: table.create(sync, checkfirst=True))
                schema_ready[0] = True
        if not write and not isolated_static:
            async with engine.connect() as conn:
                ro_conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
                now, mono = await resolve_now(ro_conn, clock)
                if sqlite_mode and snapshot:
                    if not ro_conn.in_transaction():
                        await ro_conn.execute(text("SELECT 1"))
                    raw = (await ro_conn.get_raw_connection()).driver_connection
                    if not getattr(raw, "in_transaction", False):
                        await ro_conn.execute(text("BEGIN DEFERRED"))
                    try:
                        yield ro_conn, now, mono
                    finally:
                        with contextlib.suppress(Exception):
                            await ro_conn.execute(text("ROLLBACK"))
                else:
                    yield ro_conn, now, mono
        else:
            async with guard(), engine.begin() as conn:
                if sqlite_mode and write:
                    await conn.execute(_SQLITE_WRITE_LOCK)
                now, mono = await resolve_now(conn, clock)
                yield conn, now, mono
    except Exception as exc:
        if _is_unavailable_error(exc):
            raise CacheUnavailableError("Database cache store unavailable") from exc
        raise


async def add_cache_row(
    conn: AsyncConnection,
    table: Any,
    key: str,
    raw: str,
    ttl: float,
    stale_ttl: float | None,
    now: datetime,
) -> tuple[bool, int]:
    stamp = await db_write_stamp(conn)
    ins = insert_for_dialect(table, conn.dialect.name).values(
        key=key,
        value=raw,
        expires_at=now + timedelta(seconds=ttl),
        stale_until=now + timedelta(seconds=stale_ttl) if stale_ttl is not None else None,
        written_at=stamp,
    )
    upsert = ins.on_conflict_do_update(
        index_elements=[table.c.key],
        set_={
            "value": ins.excluded.value,
            "expires_at": ins.excluded.expires_at,
            "stale_until": ins.excluded.stale_until,
            "written_at": ins.excluded.written_at,
        },
        where=table.c.expires_at <= now,
    )
    return (await conn.execute(upsert)).rowcount == 1, stamp


__all__ = [
    "add_cache_row",
    "alive_filter",
    "cache_tx",
    "db_write_stamp",
    "increment_cache_row",
    "insert_for_dialect",
    "resolve_now",
    "row_to_entry",
    "should_prune",
    "touch_cache_row",
    "upsert_rows",
]
