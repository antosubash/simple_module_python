"""Cached list of roles for admin-page rendering.

Roles are seed data: migrations seed ``user``, ``create_admin`` adds
``admin`` the first time an administrator is created (the setup wizard), and
startup adds a row for every role a module names in ``map_role``.
Caching on ``app.state`` lets admin views build Inertia payloads without a
per-request ``SELECT * FROM users_role``.

The cache stores detached :class:`RoleSummary` values (not ORM objects, which
would blow up on attribute access after their session closes). Each view is
responsible for shaping them into whatever the page needs.

Refresh entry points:

* ``UsersModule.on_startup`` — initial population.
* ``publish_roles_changed(app)`` — announces on :data:`CHANNEL` that the role
  set changed (the setup wizard's first-administrator action, since
  ``create_admin`` may create the admin role). Every worker, the publisher
  included, empties its cache and the next read repopulates it lazily.
* ``refresh_roles_cache(app)`` — reload now in this process.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from simple_module_core.modules.app_state import get_services
from simple_module_db.engine.independent import committed_read_session
from sqlalchemy import select

from users.models import Role

if TYPE_CHECKING:
    from fastapi import FastAPI
    from simple_module_core.eventing.invalidation import InvalidationBus

CHANNEL = "users.roles"
# Invalidation only ever forgets and delivery is not guaranteed, so the cache
# still expires on its own (and a refresh racing an invalidation cannot pin a
# stale list for longer than this).
TTL_SECONDS = 300.0


@dataclass(frozen=True, slots=True)
class RoleSummary:
    """Minimal role projection safe to hold across request boundaries."""

    id: str
    name: str


async def refresh_roles_cache(app: FastAPI) -> list[RoleSummary]:
    """Reload the roles list from the DB into ``app.state.users.roles_cache``."""
    async with committed_read_session(app) as db:
        result = await db.execute(select(Role.id, Role.name).order_by(Role.name))
        cached = [RoleSummary(id=str(r.id), name=r.name) for r in result.all()]
    app.state.users.roles_cache = cached
    app.state.users.roles_cache_loaded_at = time.monotonic()
    return cached


async def get_roles_cache(app: FastAPI) -> list[RoleSummary]:
    """Return the cached roles list, populating it from the DB on first miss.

    The cache is pre-warmed in ``UsersModule.on_startup``. The lazy fallback
    covers scenarios where startup ran before the ``users_role`` table had any
    rows. Once populated, calls are O(1) attribute reads until it is forgotten
    (:data:`CHANNEL`) or older than :data:`TTL_SECONDS`.
    """
    state = app.state.users
    cached = state.roles_cache
    if cached and time.monotonic() - state.roles_cache_loaded_at < TTL_SECONDS:
        return cached
    return await refresh_roles_cache(app)


def forget_roles_cache(app: FastAPI) -> None:
    """Empty this process's cache; :func:`get_roles_cache` refills it on next read."""
    state = getattr(app.state, "users", None)
    if state is not None:  # a message can arrive before register_settings ran
        state.roles_cache = []


def subscribe(bus: InvalidationBus, app: FastAPI) -> None:
    """Wire :data:`CHANNEL` to :func:`forget_roles_cache` for *app*."""
    bus.subscribe(CHANNEL, lambda _invalidation: forget_roles_cache(app))


async def publish_roles_changed(app: FastAPI) -> None:
    """Tell every worker the role set changed. Call after the change committed.

    Falls back to a local eviction when the app has no bus (single-module test
    harnesses), so the change is never silently ignored.
    """
    bus = getattr(get_services(app), "invalidation", None)
    if bus is None:
        forget_roles_cache(app)
        return
    await bus.publish(CHANNEL)
