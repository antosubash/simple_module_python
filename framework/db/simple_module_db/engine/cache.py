"""Database-backed :class:`~simple_module_core.cache._types.CacheStore` (GH #1458).

Stores serialized JSON entries in the framework-owned ``sm_cache`` table using
independent transactions (so cached writes survive caller rollbacks). Uses the
database clock in production and switches to ``utcnow()`` automatically when
``TestClock`` overrides it (or when an explicit ``clock=`` callable is passed).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncGenerator, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, ClassVar, Final

import sqlalchemy as sa
from simple_module_core.cache._codec import parse_counter
from simple_module_core.cache._types import (
    DEFAULT_PRUNE_INTERVAL,
    CacheUnavailableError,
    StoredEntry,
)
from simple_module_core.runtime.datetimes import Clock, aware
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from sqlmodel import Field

from simple_module_db.engine._cache_sql import (
    _SQLITE_WRITE_LOCK,
    insert_for_dialect,
    resolve_now,
    should_prune,
)
from simple_module_db.engine.leases import _is_unavailable_error
from simple_module_db.models.base import create_module_base
from simple_module_db.models.types import AwareDateTime
from simple_module_db.queries.search import LIKE_ESCAPE_CHAR, like_prefix_pattern

CACHE_METADATA_NAME: Final = "sm"
TABLE_CACHE: Final = "sm_cache"
KEY_MAX_LENGTH: Final = 512

Base = create_module_base(CACHE_METADATA_NAME)


class CacheRow(Base, table=True):  # ty: ignore[unsupported-base]
    """One cached entry. ``value`` holds UTF-8 JSON (never pickle)."""

    __audit_redact_fields__: ClassVar[set[str]] = {"value"}

    __tablename__ = TABLE_CACHE

    key: str = Field(primary_key=True, max_length=KEY_MAX_LENGTH)
    value: str = Field(sa_type=sa.Text())
    expires_at: datetime = Field(sa_type=AwareDateTime(), index=True)
    stale_until: datetime | None = Field(
        default=None, sa_type=AwareDateTime(), nullable=True, index=True
    )


_T = CacheRow.__table__


def _alive_filter(now: datetime) -> Any:
    return or_(_T.c.expires_at > now, and_(_T.c.stale_until.is_not(None), _T.c.stale_until > now))


def _row_to_entry(row: Any) -> StoredEntry:
    stale = aware(row.stale_until) if row.stale_until is not None else None
    return StoredEntry(raw=row.value, expires_at=aware(row.expires_at), stale_until=stale)


class DbCacheStore:
    """Cache stored in ``sm_cache``, shared by every process on the database."""

    def __init__(
        self,
        engine: AsyncEngine,
        *,
        clock: Clock | None = None,
        prune_interval: float | None = DEFAULT_PRUNE_INTERVAL,
        owns_engine: bool = False,
    ) -> None:
        self._engine = engine
        self._clock = clock
        self._prune_interval = prune_interval
        self._owns_engine = owns_engine
        self._last_prune: float | None = None
        self._sqlite = engine.dialect.name == "sqlite"
        self._lock: asyncio.Lock | None = None
        self._lock_loop: asyncio.AbstractEventLoop | None = None

    def _guard(self) -> contextlib.AbstractAsyncContextManager[Any]:
        if not self._sqlite:
            return contextlib.nullcontext()
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock, self._lock_loop = asyncio.Lock(), loop
        return self._lock

    @contextlib.asynccontextmanager
    async def _tx(self, *, write: bool = False) -> AsyncGenerator[tuple[AsyncConnection, datetime]]:
        try:
            async with self._guard(), self._engine.begin() as conn:
                if self._sqlite and write:
                    await conn.execute(_SQLITE_WRITE_LOCK)
                yield conn, await resolve_now(conn, self._clock)
        except Exception as exc:
            if _is_unavailable_error(exc):
                raise CacheUnavailableError("Database cache store unavailable") from exc
            raise

    async def _maybe_prune(self, conn: AsyncConnection, now: datetime) -> None:
        due, stamp = should_prune(self._last_prune, self._prune_interval)
        if not due:
            return
        self._last_prune = stamp
        await conn.execute(
            delete(_T).where(func.coalesce(_T.c.stale_until, _T.c.expires_at) <= now)
        )

    async def get_entry(self, key: str) -> StoredEntry | None:
        async with self._tx() as (conn, now):
            stmt = select(_T.c.value, _T.c.expires_at, _T.c.stale_until).where(
                _T.c.key == key, _alive_filter(now)
            )
            row = (await conn.execute(stmt)).first()
            return _row_to_entry(row) if row is not None else None

    async def put_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> None:
        async with self._tx(write=True) as (conn, now):
            expires_at = now + timedelta(seconds=ttl)
            stale_until = now + timedelta(seconds=stale_ttl) if stale_ttl is not None else None
            ins = insert_for_dialect(_T, conn.dialect.name).values(
                key=key, value=raw, expires_at=expires_at, stale_until=stale_until
            )
            await conn.execute(
                ins.on_conflict_do_update(
                    index_elements=[_T.c.key],
                    set_={"value": raw, "expires_at": expires_at, "stale_until": stale_until},
                )
            )
            await self._maybe_prune(conn, now)

    async def add_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> bool:
        async with self._tx(write=True) as (conn, now):
            expires_at = now + timedelta(seconds=ttl)
            stale_until = now + timedelta(seconds=stale_ttl) if stale_ttl is not None else None
            ins = insert_for_dialect(_T, conn.dialect.name).values(
                key=key, value=raw, expires_at=expires_at, stale_until=stale_until
            )
            inserted = (await conn.execute(ins.on_conflict_do_nothing())).rowcount == 1
            if not inserted:
                upd = (
                    update(_T)
                    .where(_T.c.key == key, _T.c.expires_at <= now)
                    .values(value=raw, expires_at=expires_at, stale_until=stale_until)
                )
                inserted = (await conn.execute(upd)).rowcount == 1
            await self._maybe_prune(conn, now)
            return inserted

    async def many_entries(self, keys: Sequence[str]) -> dict[str, StoredEntry]:
        if not keys:
            return {}
        async with self._tx() as (conn, now):
            stmt = select(_T.c.key, _T.c.value, _T.c.expires_at, _T.c.stale_until).where(
                _T.c.key.in_(list(keys)), _alive_filter(now)
            )
            rows = (await conn.execute(stmt)).all()
            return {row.key: _row_to_entry(row) for row in rows}

    async def put_many_entries(self, items: Mapping[str, str], ttl: float) -> None:
        if not items:
            return
        async with self._tx(write=True) as (conn, now):
            expires_at = now + timedelta(seconds=ttl)
            for key, raw in items.items():
                ins = insert_for_dialect(_T, conn.dialect.name).values(
                    key=key, value=raw, expires_at=expires_at, stale_until=None
                )
                await conn.execute(
                    ins.on_conflict_do_update(
                        index_elements=[_T.c.key],
                        set_={"value": raw, "expires_at": expires_at, "stale_until": None},
                    )
                )
            await self._maybe_prune(conn, now)

    async def pull_entry(self, key: str) -> StoredEntry | None:
        async with self._tx(write=True) as (conn, now):
            stmt = select(_T.c.value, _T.c.expires_at, _T.c.stale_until).where(_T.c.key == key)
            if not self._sqlite:
                stmt = stmt.with_for_update()
            row = (await conn.execute(stmt)).first()
            if row is None:
                return None
            await conn.execute(delete(_T).where(_T.c.key == key))
            entry = _row_to_entry(row)
            return entry if entry.is_alive(now) else None

    async def touch(self, key: str, ttl: float) -> bool:
        async with self._tx(write=True) as (conn, now):
            stmt = select(_T.c.expires_at, _T.c.stale_until).where(
                _T.c.key == key, _T.c.expires_at > now
            )
            if not self._sqlite:
                stmt = stmt.with_for_update()
            row = (await conn.execute(stmt)).first()
            if row is None:
                return False
            new_expires = now + timedelta(seconds=ttl)
            new_stale = aware(row.stale_until) if row.stale_until is not None else None
            if new_stale is not None and new_stale < new_expires:
                new_stale = new_expires
            upd = (
                update(_T)
                .where(_T.c.key == key, _T.c.expires_at > now)
                .values(expires_at=new_expires, stale_until=new_stale)
            )
            return (await conn.execute(upd)).rowcount == 1

    async def _increment_locked(
        self, conn: AsyncConnection, key: str, amount: int, now: datetime, ttl: float | None
    ) -> int | None:
        stmt = select(_T.c.value, _T.c.expires_at).where(_T.c.key == key)
        if not self._sqlite:
            stmt = stmt.with_for_update()
        row = (await conn.execute(stmt)).first()
        if row is None or aware(row.expires_at) <= now:
            if ttl is None:
                return None
            expires_at = now + timedelta(seconds=ttl)
            ins = insert_for_dialect(_T, conn.dialect.name).values(
                key=key, value=json.dumps(amount), expires_at=expires_at, stale_until=None
            )
            await conn.execute(
                ins.on_conflict_do_update(
                    index_elements=[_T.c.key],
                    set_={
                        "value": json.dumps(amount),
                        "expires_at": expires_at,
                        "stale_until": None,
                    },
                )
            )
            return amount
        updated = parse_counter(row.value) + amount
        await conn.execute(update(_T).where(_T.c.key == key).values(value=json.dumps(updated)))
        return updated

    async def increment(self, key: str, amount: int = 1) -> int | None:
        async with self._tx(write=True) as (conn, now):
            return await self._increment_locked(conn, key, amount, now, ttl=None)

    async def increment_or_add(self, key: str, amount: int = 1, *, ttl: float) -> int:
        async with self._tx(write=True) as (conn, now):
            result = await self._increment_locked(conn, key, amount, now, ttl=ttl)
            await self._maybe_prune(conn, now)
            assert result is not None
            return result

    async def forget(self, key: str) -> bool:
        async with self._tx(write=True) as (conn, now):
            res = await conn.execute(delete(_T).where(_T.c.key == key, _alive_filter(now)))
            return (res.rowcount or 0) > 0

    async def flush(self, *, prefix: str | None = None) -> int:
        async with self._tx(write=True) as (conn, _now):
            stmt = delete(_T)
            if prefix is not None:
                stmt = stmt.where(
                    _T.c.key.like(like_prefix_pattern(prefix), escape=LIKE_ESCAPE_CHAR)
                )
            res = await conn.execute(stmt)
            return int(res.rowcount or 0)

    async def prune(self) -> int:
        async with self._tx(write=True) as (conn, now):
            res = await conn.execute(
                delete(_T).where(func.coalesce(_T.c.stale_until, _T.c.expires_at) <= now)
            )
            return int(res.rowcount or 0)

    async def aclose(self) -> None:
        if self._owns_engine:
            await self._engine.dispose()


__all__ = ["CACHE_METADATA_NAME", "KEY_MAX_LENGTH", "TABLE_CACHE", "CacheRow", "DbCacheStore"]
