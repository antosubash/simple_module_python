"""Engine isolation and query predicate helpers for :mod:`simple_module_db.engine.cache`."""

from __future__ import annotations

from typing import Any, Final

from sqlalchemy import event, func, or_
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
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


__all__ = ["is_in_memory_sqlite", "prefix_pred", "resolve_cache_engine", "stale_stamp_pred"]
