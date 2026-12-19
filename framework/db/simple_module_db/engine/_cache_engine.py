"""Engine isolation and query predicate helpers for :mod:`simple_module_db.engine.cache`."""

from __future__ import annotations

import itertools
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Final

from simple_module_core.cache._types import StoredEntry
from sqlalchemy import String, any_, bindparam, event, func, literal_column, or_, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool, StaticPool

from simple_module_db.engine.session import _sqlite_url_flags
from simple_module_db.queries.search import LIKE_ESCAPE_CHAR, like_prefix_pattern

_INTERNAL_LISTENER_MODULES: Final = ("sqlalchemy.engine.create", "sqlalchemy.util.langhelpers")


def is_in_memory_sqlite(engine: AsyncEngine) -> bool:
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
    if is_in_memory_sqlite(engine):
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


def prefix_pred(table: Any, prefix: str, *, sqlite_mode: bool) -> Any:
    if sqlite_mode:
        return func.substr(table.c.key, 1, len(prefix)) == prefix
    return table.c.key.like(like_prefix_pattern(prefix), escape=LIKE_ESCAPE_CHAR)


def stale_stamp_pred(table: Any, before_stamp: int) -> Any:
    return or_(table.c.written_at.is_(None), table.c.written_at < before_stamp)


def _single_query_key_pred(dialect: str, table: Any, keys: Sequence[str]) -> Any | None:
    key_list = list(keys)
    if dialect == "postgresql":
        return table.c.key == any_(bindparam("keys", key_list, type_=postgresql.ARRAY(String())))
    if dialect == "sqlite":
        if len(key_list) <= 5000:
            return table.c.key.in_(key_list)
        subq = select(literal_column("value")).select_from(func.json_each(json.dumps(key_list)))
        return table.c.key.in_(subq)
    return None


async def fetch_many_rows(
    conn: AsyncConnection,
    table: Any,
    keys: Sequence[str],
    now: datetime,
    mono: float | None,
    *,
    alive_filter_fn: Any,
    row_to_entry_fn: Any,
) -> dict[str, StoredEntry]:
    cols = (table.c.key, table.c.value, table.c.expires_at, table.c.stale_until, table.c.written_at)
    pred = _single_query_key_pred(conn.dialect.name, table, keys)
    if pred is not None:
        stmt = select(*cols).where(pred, alive_filter_fn(table, now))
        return {
            row.key: row_to_entry_fn(row, observed_at=now, observed_mono=mono)
            for row in (await conn.execute(stmt)).all()
        }
    out: dict[str, StoredEntry] = {}
    for batch in itertools.batched(keys, 5000):
        stmt = select(*cols).where(table.c.key.in_(list(batch)), alive_filter_fn(table, now))
        for row in (await conn.execute(stmt)).all():
            out[row.key] = row_to_entry_fn(row, observed_at=now, observed_mono=mono)
    return out


__all__ = [
    "fetch_many_rows",
    "is_in_memory_sqlite",
    "prefix_pred",
    "resolve_cache_engine",
    "stale_stamp_pred",
]
