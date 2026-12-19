"""Cache store selection, process wiring, and opt-in scheduled prune helper."""

from __future__ import annotations

import importlib.util
import logging
from collections.abc import Sequence

from simple_module_core.access.tenancy import DEFAULT_TENANT_ID, TenancyMode
from simple_module_core.cache._discard import DiscardCacheStore
from simple_module_core.cache._failover import FailoverCacheStore
from simple_module_core.cache._keys import validate_failover_stores
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache._types import VALID_CACHE_STORES, CacheStore
from simple_module_core.cache.manager import CacheManager, configure_cache
from simple_module_core.runtime.schedule import ScheduleContext, ScheduledJob
from simple_module_db.engine.cache import DbCacheStore
from simple_module_db.engine.provider import DatabaseProvider, detect_provider
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import NullPool

from simple_module_hosting.caching._redis import RedisCacheStore

logger = logging.getLogger(__name__)


def _redis_installed() -> bool:
    return importlib.util.find_spec("redis") is not None


def _build_engine_from_url(database_url: str) -> AsyncEngine:
    from simple_module_db.engine.session import _sqlite_url_flags, init_db

    is_file, _, _ = _sqlite_url_flags(database_url)
    is_memory_sqlite = detect_provider(database_url) == DatabaseProvider.SQLITE and not is_file
    # Pool-less engine so Celery workers crossing event loops never reuse stale connections
    # (except in-memory SQLite, which loses schema/data across NullPool connections).
    return (
        init_db(database_url).engine
        if is_memory_sqlite
        else init_db(database_url, poolclass=NullPool).engine
    )


def _supports_auto_db(*, engine: AsyncEngine | None, database_url: str | None) -> bool:
    # Auto mode picks DbCacheStore for Postgres (concurrent MVCC); SQLite defaults to memory
    # so StaticPool never shares caller connections and BEGIN IMMEDIATE never deadlocks requests.
    if engine is not None:
        return getattr(getattr(engine, "dialect", None), "name", None) == "postgresql"
    if database_url:
        return detect_provider(database_url) == DatabaseProvider.POSTGRESQL
    return False


def _build_single_store(
    kind: str,
    *,
    redis_url: str | None,
    engine: AsyncEngine | None,
    database_url: str | None,
) -> CacheStore:
    if kind == "memory":
        return MemoryCacheStore()
    if kind == "discard":
        return DiscardCacheStore()
    if kind == "redis":
        if not redis_url:
            raise ValueError("SM_CACHE_STORE='redis' requires SM_REDIS_URL to be configured")
        if not _redis_installed():
            raise RuntimeError(
                "SM_CACHE_STORE='redis' requires the 'redis' package to be installed"
            )
        return RedisCacheStore(redis_url)
    if kind == "database":
        if engine is None and database_url:
            return DbCacheStore(_build_engine_from_url(database_url), owns_engine=True)
        if engine is None:
            raise ValueError("SM_CACHE_STORE='database' requires a database engine or URL")
        return DbCacheStore(engine)
    raise ValueError(
        f"Unknown cache store kind {kind!r}; expected one of {sorted(VALID_CACHE_STORES)}"
    )


def _resolve_failover_chain(
    configured: Sequence[str],
    *,
    redis_url: str | None,
    auto_db: bool,
) -> tuple[str, ...]:
    if configured:
        return validate_failover_stores(list(configured))
    if redis_url and _redis_installed():
        return ("redis", "database") if auto_db else ("redis", "memory")
    return ("database", "memory") if auto_db else ("memory",)


def _pick_auto_store(*, redis_url: str | None, auto_db: bool) -> str:
    if redis_url and _redis_installed():
        return "redis"
    if auto_db:
        return "database"
    return "memory"


def build_cache_manager(
    *,
    store: str = "auto",
    prefix: str = "",
    failover_stores: Sequence[str] = (),
    redis_url: str | None = None,
    engine: AsyncEngine | None = None,
    database_url: str | None = None,
    tenancy_mode: TenancyMode = TenancyMode.SINGLE,
    default_tenant_id: str = DEFAULT_TENANT_ID,
) -> CacheManager:
    """Construct a :class:`CacheManager` from resolved host settings."""
    choice = store.strip().lower()
    if choice not in VALID_CACHE_STORES:
        raise ValueError(
            f"Invalid SM_CACHE_STORE {store!r}; expected one of {sorted(VALID_CACHE_STORES)}"
        )
    auto_db = _supports_auto_db(engine=engine, database_url=database_url)
    stores: dict[str, CacheStore] = {}
    if choice == "auto":
        choice = _pick_auto_store(redis_url=redis_url, auto_db=auto_db)
    if choice == "failover":
        chain = _resolve_failover_chain(failover_stores, redis_url=redis_url, auto_db=auto_db)
        members = [
            _build_single_store(
                name,
                redis_url=redis_url,
                engine=engine,
                database_url=database_url,
            )
            for name in chain
        ]
        for name, member in zip(chain, members, strict=True):
            stores[name] = member
        default_store = FailoverCacheStore(members, owns_stores=False)
    else:
        default_store = _build_single_store(
            choice,
            redis_url=redis_url,
            engine=engine,
            database_url=database_url,
        )
    stores["default"] = default_store
    return CacheManager(
        stores,
        default_store="default",
        prefix=prefix,
        tenancy_mode=tenancy_mode,
        default_tenant_id=default_tenant_id,
    )


def configure_process_cache(
    *,
    store: str = "auto",
    prefix: str = "",
    failover_stores: Sequence[str] = (),
    redis_url: str | None = None,
    engine: AsyncEngine | None = None,
    database_url: str | None = None,
    tenancy_mode: TenancyMode = TenancyMode.SINGLE,
    default_tenant_id: str = DEFAULT_TENANT_ID,
) -> CacheManager:
    """Build and install the process-wide :class:`CacheManager`."""
    manager = build_cache_manager(
        store=store,
        prefix=prefix,
        failover_stores=failover_stores,
        redis_url=redis_url,
        engine=engine,
        database_url=database_url,
        tenancy_mode=tenancy_mode,
        default_tenant_id=default_tenant_id,
    )
    configure_cache(manager)
    logger.debug("Cache uses %s", type(manager.default().store).__name__)
    return manager


def cache_prune_job(
    *,
    name: str = "sm.cache.prune",
    interval_seconds: float = 3600.0,
    ttl: float = 300.0,
    timeout: float = 120.0,
    store: str | None = None,
) -> ScheduledJob:
    """Return an opt-in :class:`ScheduledJob` that prunes expired cache entries."""

    async def _prune(ctx: ScheduleContext) -> None:
        await ctx.app.state.sm.cache.prune(store)

    return ScheduledJob(
        name=name,
        handler=_prune,
        interval_seconds=interval_seconds,
        scope="platform",
        ttl=ttl,
        timeout=timeout,
        description="Prune expired entries from the configured cache store.",
    )


__all__ = [
    "VALID_CACHE_STORES",
    "build_cache_manager",
    "cache_prune_job",
    "configure_process_cache",
]
