"""Short-lived, app-local admin summaries (state totals and role options).

This worker forgets its entries when a transaction that wrote a ``User``,
``Role`` or ``UserRole`` through the ORM commits. Other workers learn of a
change only through :func:`publish_after_commit`, which the admin service's
write paths call explicitly; other writes (logins, lockout counters, password
changes) publish nothing. Without a cross-process transport, or if a message
is lost, another worker shows old totals until :data:`TTL_SECONDS` expires;
these figures are informational and never gate access.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import FastAPI
from simple_module_core.eventing.invalidation import InvalidationBus
from simple_module_core.runtime.singleflight import SingleFlight
from simple_module_db.engine.callbacks import register_on_commit
from simple_module_db.engine.independent import committed_read_session
from sqlalchemy import event, func, select
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, SessionTransaction
from sqlalchemy.pool import StaticPool
from sqlmodel import col

from users.admin.user_state import STATUS_CONDITIONS
from users.contracts.schemas import RoleListItem
from users.models import Role, User, UserRole

logger = logging.getLogger(__name__)

CHANNEL = "users.admin_summary"
TTL_SECONDS = 30.0
_COUNTS, _ROLES = "counts", "roles"


async def load_counts(db: AsyncSession) -> dict[str, int]:
    """One scan with ``COUNT(*) FILTER (WHERE …)`` per state rather than a
    round-trip each (Postgres and SQLite >= 3.30 both support it)."""
    keys = ("active", "unverified", "invited")
    stmt = select(*(func.count().filter(STATUS_CONDITIONS[k]()) for k in keys)).select_from(User)
    row = (await db.execute(stmt)).one()
    return {key: int(value) for key, value in zip(keys, row, strict=True)}


async def load_roles(db: AsyncSession) -> list[RoleListItem]:
    stmt = (
        select(
            Role.id,
            Role.name,
            Role.description,
            func.count(col(UserRole.user_id)).label("user_count"),
        )
        .outerjoin(UserRole, col(UserRole.role_id) == Role.id)
        .group_by(Role.id)
        .order_by(Role.name)
    )
    return [RoleListItem.model_construct(**row._mapping) for row in (await db.execute(stmt)).all()]


class SummaryCache:
    def __init__(self) -> None:
        self.slots: dict[str, tuple[Any, float]] = {}
        self.flights = SingleFlight()
        self.generation = 0
        self.wired = False

    def get(self, key: str) -> Any:
        slot = self.slots.get(key)
        return slot[0] if slot is not None and time.monotonic() < slot[1] else None

    def forget(self) -> None:
        self.slots.clear()
        self.generation += 1


def _cache(app: FastAPI) -> SummaryCache:
    """The app's cache, created on first use.

    Lazy so ``register_invalidations`` only subscribes: it must not assume an
    app it can write state onto (the hook is also called app-less).
    """
    cache = getattr(app.state, "users_admin_summary", None)
    if cache is None:
        cache = app.state.users_admin_summary = SummaryCache()
    return cache


async def _cached(
    app: FastAPI | None,
    db: AsyncSession,
    key: str,
    load: Callable[[AsyncSession], Awaitable[Any]],
) -> Any:
    # Service-only callers and writes in progress need their transaction's own view.
    if app is None or db.new or db.dirty or db.deleted or db.info.get(CHANNEL):
        return await load(db)
    cache = _cache(app)
    if (hit := cache.get(key)) is not None:
        return hit
    static = isinstance(app.state.sm.db.engine.pool, StaticPool)
    if not static and db.in_transaction():
        # Never wait for another checkout while holding a connection, or cache this snapshot.
        return await load(db)

    async with cache.flights.hold(key):
        if (hit := cache.get(key)) is not None:
            return hit
        generation = cache.generation
        expires = time.monotonic() + TTL_SECONDS
        if static:
            # A side session would share the caller's physical connection.
            value = await load(db)
        else:
            async with committed_read_session(app) as committed_db:
                value = await load(committed_db)
        if generation == cache.generation:
            cache.slots[key] = (value, expires)
        return value


async def get_role_summary(app: FastAPI | None, db: AsyncSession) -> list[RoleListItem]:
    """Roles with their member counts, cached for :data:`TTL_SECONDS`."""
    value = await _cached(app, db, _ROLES, load_roles)
    return [item.model_copy() for item in value]


async def get_state_counts(app: FastAPI | None, db: AsyncSession) -> dict[str, int]:
    """Active/unverified/invited totals, cached for :data:`TTL_SECONDS`."""
    return dict(await _cached(app, db, _COUNTS, load_counts))


async def publish_now(app: FastAPI | None) -> None:
    """Tell every worker to forget its summaries; the write is already durable."""
    if app is None:
        return
    try:
        await app.state.sm.invalidation.publish(CHANNEL)
    except Exception:
        logger.exception("users.admin_summary.publish_failed")


def publish_after_commit(app: FastAPI | None, db: AsyncSession) -> None:
    """Tell every worker to forget its summaries once ``db`` commits."""
    if app is None:
        return

    async def publish() -> None:
        await app.state.sm.invalidation.publish(CHANNEL)

    register_on_commit(db, publish)


def subscribe(bus: InvalidationBus, app: FastAPI) -> None:
    from users.core.roles_cache import CHANNEL as ROLES_CHANNEL

    bus.subscribe(CHANNEL, lambda _: _cache(app).forget())
    bus.subscribe(ROLES_CHANNEL, lambda _: _cache(app).forget())


# The columns ``load_counts`` aggregates (see ``users.admin.user_state``); login
# bookkeeping (last_login_at, lockout counters, rehash, session_version) is not one.
_COUNTED_USER_COLUMNS = ("is_active", "is_verified", "invited_at")


def _counted_change(user: User) -> bool:
    attrs = sa_inspect(user).attrs
    return any(attrs[name].history.has_changes() for name in _COUNTED_USER_COLUMNS)


def register_writes(app: FastAPI) -> None:
    """Forget this worker's summaries when a user/role write commits."""
    cache = _cache(app)
    if cache.wired:
        return
    cache.wired = True

    def before_flush(session: Session, *_: object) -> None:
        if (
            any(isinstance(obj, User | Role | UserRole) for obj in (*session.new, *session.deleted))
            or any(isinstance(obj, Role | UserRole) for obj in session.dirty)
            or any(_counted_change(obj) for obj in session.dirty if isinstance(obj, User))
        ):
            session.info[CHANNEL] = True

    def after_commit(session: Session) -> None:
        # Also covers fastapi-users adapters that commit before request finalization.
        if not session.in_nested_transaction() and session.info.pop(CHANNEL, False):
            cache.forget()

    def after_rollback(session: Session, transaction: SessionTransaction) -> None:
        if transaction.parent is None:
            session.info.pop(CHANNEL, None)

    session_class = app.state.sm.db.sync_session_class
    event.listen(session_class, "before_flush", before_flush)
    event.listen(session_class, "after_commit", after_commit)
    event.listen(session_class, "after_soft_rollback", after_rollback)
