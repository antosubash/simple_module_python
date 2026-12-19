"""Dialect, transaction, and SQL helpers for :mod:`simple_module_db.engine.cache`."""

from __future__ import annotations

import contextlib
import time
from collections.abc import AsyncGenerator, Callable, Sequence
from datetime import UTC, datetime
from typing import Any, Final

from simple_module_core.cache._types import CacheUnavailableError, StoredEntry
from simple_module_core.runtime.datetimes import Clock, aware, is_clock_overridden, utcnow
from sqlalchemy import event, func, or_, select, text
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool, StaticPool

from simple_module_db.engine.leases import _is_unavailable_error
from simple_module_db.engine.session import _sqlite_url_flags

_SQLITE_NOW: Final = text("strftime('%Y-%m-%d %H:%M:%f', 'now')")
_SQLITE_WRITE_LOCK: Final = text("UPDATE sm_cache SET expires_at = expires_at WHERE 1 = 0")
_INTERNAL_LISTENER_MODULES: Final = ("sqlalchemy.engine.create", "sqlalchemy.util.langhelpers")


def insert_for_dialect(table: Any, dialect: str) -> Any:
    if dialect == "postgresql":
        return postgresql.insert(table)
    if dialect == "sqlite":
        return sqlite.insert(table)
    raise NotImplementedError(f"sm_cache supports postgresql and sqlite, not {dialect}")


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
    current = time.monotonic()
    if prune_interval is None:
        return False, last_prune or 0.0
    if last_prune is None or (current - last_prune) >= prune_interval:
        return True, current
    return False, last_prune


def alive_filter(table: Any, now: datetime) -> Any:
    return or_(table.c.expires_at > now, table.c.stale_until > now)


def row_to_entry(
    row: Any, *, observed_at: datetime | None = None, observed_mono: float | None = None
) -> StoredEntry:
    stale = aware(row.stale_until) if row.stale_until is not None else None
    return StoredEntry(
        raw=row.value,
        expires_at=aware(row.expires_at),
        stale_until=stale,
        observed_at=observed_at,
        observed_mono=observed_mono,
    )


async def upsert_rows(conn: AsyncConnection, table: Any, rows: Sequence[dict[str, Any]]) -> None:
    ins = insert_for_dialect(table, conn.dialect.name)
    await conn.execute(
        ins.on_conflict_do_update(
            index_elements=[table.c.key],
            set_={
                "value": ins.excluded.value,
                "expires_at": ins.excluded.expires_at,
                "stale_until": ins.excluded.stale_until,
            },
        ),
        list(rows),
    )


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


def _is_in_memory_sqlite(engine: AsyncEngine) -> bool:
    if getattr(getattr(engine, "dialect", None), "name", None) != "sqlite":
        return False
    url = getattr(engine, "url", None)
    if url is None:
        return True
    is_file, _, _ = _sqlite_url_flags(url.render_as_string(hide_password=False))
    return not is_file


def _copy_dispatch_listeners(src_dispatch: Any, dst_target: Any) -> None:
    if src_dispatch is None:
        return
    for ev_name in dir(src_dispatch):
        if ev_name.startswith("_"):
            continue
        listeners = getattr(getattr(src_dispatch, ev_name, None), "listeners", ())
        for fn in listeners:
            if getattr(fn, "__module__", "") in _INTERNAL_LISTENER_MODULES:
                continue
            if not event.contains(dst_target, ev_name, fn):
                event.listen(dst_target, ev_name, fn)


def resolve_cache_engine(
    engine: AsyncEngine, *, owns_engine: bool
) -> tuple[AsyncEngine, bool, bool]:
    """Isolate ``StaticPool`` engines so cache transactions never commit caller transactions."""
    if not isinstance(getattr(engine, "pool", None), StaticPool):
        return engine, owns_engine, False
    if _is_in_memory_sqlite(engine):
        isolated = create_async_engine(
            "sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}
        )
        return isolated, True, True
    sync_engine = getattr(engine, "sync_engine", None)
    pool = getattr(sync_engine, "pool", None)
    creator = getattr(pool, "_creator", None)
    kwargs: dict[str, Any] = {"poolclass": NullPool}
    if creator is not None:
        kwargs["creator"] = creator
    if sync_engine is not None and (opts := sync_engine.get_execution_options()):
        kwargs["execution_options"] = dict(opts)
    cloned = create_async_engine(engine.url, **kwargs)
    if sync_engine is not None:
        _copy_dispatch_listeners(getattr(pool, "dispatch", None), cloned.sync_engine)
        _copy_dispatch_listeners(getattr(sync_engine, "dispatch", None), cloned.sync_engine)
    return cloned, True, False


__all__ = [
    "alive_filter",
    "cache_tx",
    "insert_for_dialect",
    "resolve_cache_engine",
    "resolve_now",
    "row_to_entry",
    "should_prune",
    "upsert_rows",
]
