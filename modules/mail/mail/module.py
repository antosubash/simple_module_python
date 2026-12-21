"""Mail module — the app's outgoing-mail transport, configured from the DB."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from simple_module_core.mailer.mail import install_mail_resolver, install_mail_sender
from simple_module_core.modules.module import ModuleBase, ModuleMeta
from simple_module_core.web.health import HealthCheck, HealthRegistry

from mail.core import constants as c

if TYPE_CHECKING:
    from fastapi import FastAPI
    from simple_module_core.eventing.events import EventBus
    from simple_module_core.eventing.invalidation import InvalidationBus
    from simple_module_core.migrations.data_compatibility import DataCompatibilityIssue


class MailModule(ModuleBase):
    meta = ModuleMeta(
        name=c.MODULE_NAME,
        # ``Settings``: the runtime re-reads overrides through its SettingsStore.
        depends_on=[c.MODULE_SETTINGS],
    )

    def register_settings(self, app: FastAPI) -> None:
        from simple_module_core.settings.module_settings import register_module_settings

        from mail.core.settings import MailSettings
        from mail.core.state import MailState

        register_module_settings(
            app, c.MODULE_PACKAGE, MailSettings, lambda s: MailState(settings=s)
        )

    def register_health_checks(self, registry: HealthRegistry) -> None:
        from mail.delivery.runtime import check_smtp

        registry.add(
            HealthCheck(
                name=c.CHECK_MAILER,
                check=check_smtp,
                # On demand only: this authenticates against the mail provider,
                # which must not happen on a readiness-probe timer.
                probe=False,
            )
        )

    def register_event_handlers(self, bus: EventBus, app: FastAPI | None) -> None:
        # Before the ``app is None`` return: the outbox worker builds modules
        # without an app and still has to send durable mail.
        from mail.delivery.runtime import resolve_sender_from_db

        install_mail_resolver(resolve_sender_from_db)
        if app is None:
            return

        from settings.contracts.events import SettingsReloaded

        from mail.delivery.runtime import install_app_sender

        async def _reinstall(event: SettingsReloaded) -> None:
            from mail.core.transports import get_mail_transport

            if event.package != c.MODULE_PACKAGE:
                transport = get_mail_transport(
                    app.state.mail.settings.backend,
                    development=app.state.sm.settings.environment == "development",
                )
                if event.package != transport.package:
                    return
            install_app_sender(app)

        bus.subscribe(SettingsReloaded, _reinstall)

    def register_invalidations(self, bus: InvalidationBus, app: FastAPI) -> None:
        from settings.core.invalidation import CHANNEL
        from simple_module_core.eventing.invalidation_refresh import InvalidationRefresh

        from mail.delivery.runtime import install_app_sender

        async def retry_failed_sender(key: str | None) -> None:
            # Hydration can succeed while construction fails, leaving no later change event.
            if app.state.mail.sender_failed:
                install_app_sender(app)

        self._refresh = InvalidationRefresh(bus, CHANNEL, retry_failed_sender)

    async def check_data_compatibility(self, db: Any) -> list[DataCompatibilityIssue]:
        from mail.core.data_compatibility import check_data_compatibility

        return await check_data_compatibility(db)

    async def on_startup(self, app: FastAPI) -> None:
        from mail.delivery.runtime import install_app_sender, warn_if_console_in_production

        install_app_sender(app)
        warn_if_console_in_production(
            app.state.mail.settings.backend, app.state.sm.settings.environment
        )
        if hasattr(self, "_refresh"):
            self._refresh.start()

    async def on_shutdown(self, app: FastAPI) -> None:
        if hasattr(self, "_refresh"):
            await self._refresh.stop()
        install_mail_sender(None)
        install_mail_resolver(None)
