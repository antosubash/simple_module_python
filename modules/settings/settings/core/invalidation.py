"""Rehydrate module settings and notify local consumers only after durable writes."""

import logging

from fastapi import FastAPI
from simple_module_core.eventing.events import EventBus
from simple_module_core.eventing.invalidation import InvalidationBus
from simple_module_core.eventing.invalidation_refresh import InvalidationRefresh
from simple_module_core.modules.app_state import get_services
from simple_module_core.settings.module_settings import module_settings_registry
from simple_module_core.settings.settings_hydrate import hydrate_settings
from simple_module_core.settings.stored_settings import lenient_dropped_fields
from simple_module_db.queries.stored_settings import settings_table_exists

from settings.contracts.events import SettingsReloaded
from settings.module_settings.store import SettingsStore

CHANNEL = "settings.modules"
logger = logging.getLogger(__name__)


async def reload_package(app: FastAPI, bus: EventBus, store: SettingsStore, package: str) -> None:
    cls = module_settings_registry(app).get(package)
    if cls is None:
        return
    services = getattr(app.state, package, None)
    if services is None:
        return
    hydrated = await hydrate_settings(cls, store, package, lenient=True)
    old_dropped = lenient_dropped_fields(services.settings)
    new_dropped = lenient_dropped_fields(hydrated)
    changed = tuple(
        sorted(
            {
                *(
                    name
                    for name in cls.model_fields
                    if getattr(services.settings, name) != getattr(hydrated, name)
                ),
                *(
                    name
                    for name in set(old_dropped) | set(new_dropped)
                    if old_dropped.get(name) != new_dropped.get(name)
                ),
            }
        )
    )
    services.settings = hydrated
    if changed:
        await bus.publish(SettingsReloaded(package=package, changed=changed))


def reload_on_commit(app: FastAPI, bus: EventBus, store: SettingsStore, package: str) -> None:
    async def committed() -> None:
        invalidation = getattr(get_services(app), "invalidation", None)
        if invalidation is None:
            await reload_package(app, bus, store, package)
        else:
            await invalidation.publish(CHANNEL, key=package)

    store.on_commit(committed)


def subscribe(bus: InvalidationBus, app: FastAPI) -> InvalidationRefresh:
    from settings.core.service import SettingService

    async def reload(key: str | None) -> None:
        async with app.state.sm.db.session_factory() as db:
            if not await settings_table_exists(db):  # fresh install, before migrations
                return
            store = SettingsStore(SettingService(db))
            packages = [key] if key is not None else module_settings_registry(app).all_packages()
            for package in packages:
                # One package's failed read or invalid cross-field rule must not
                # starve the packages after it on every later cycle.
                try:
                    await reload_package(app, app.state.sm.event_bus, store, package)
                except Exception:
                    logger.exception("Reloading %s settings failed; keeping current ones", package)
                    await db.rollback()

    return InvalidationRefresh(bus, CHANNEL, reload)
