"""Shared test Settings helpers for fixtures and build_test_app."""

from __future__ import annotations

from pydantic_settings import BaseSettings, PydanticBaseSettingsSource
from simple_module_hosting.config.settings import Settings

from simple_module_test.db.database import database_url_for_tests


class _IsolatedTestSettings(Settings):
    """Settings subclass ignoring env vars and dotenv files for build_test_app."""

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings,)


_multi_tenant_default = True


def set_default_multi_tenant(value: bool) -> None:
    """Set the ``multi_tenant`` value test settings use (the plugin's ``sm_test_multi_tenant``)."""
    global _multi_tenant_default
    _multi_tenant_default = value


def build_test_settings(*, isolated: bool = False) -> Settings:
    """Return test Settings ignoring dotenv files (and env vars when ``isolated=True``).

    ``multi_tenant`` is on unless the project's pytest config says otherwise
    (``sm_test_multi_tenant = false``).
    """
    cls = _IsolatedTestSettings if isolated else Settings
    return cls(
        _env_file=None,
        database_url=database_url_for_tests(),
        environment="testing",
        secret_key="test-secret-key",
        multi_tenant=_multi_tenant_default,
        tenant_header="X-Tenant-ID",
        auth_provider="users",
        vite_dev_url="http://localhost:5050",
        in_process_scheduler=False,
    )
