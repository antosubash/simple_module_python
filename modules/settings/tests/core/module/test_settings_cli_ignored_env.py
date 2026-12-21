"""``import-from-env`` does not warn about variables it is about to import."""

from __future__ import annotations

import logging

from fastapi import FastAPI
from settings.cli import (
    _held_ignored_env_warnings,
    _release_unimported,
    import_from_env_impl,
)
from simple_module_core.settings.module_settings import module_settings_registry
from simple_module_core.settings.settings_base import DbBackedSettings, warn_ignored_env_vars


class _OidcLike(DbBackedSettings):
    role_mapping: str = ""
    client_id: str = ""


class _Store:
    def __init__(self):
        self.rows = {}

    async def get_overrides(self, package):
        return {}

    async def set_override(self, package, field, raw, vtype):
        self.rows[package, field] = raw


ENV = {"SM_OIDC_ROLE_MAPPING": '{"admin":"admin"}', "SM_OIDC_CLIENT_ID": "abc"}


def _boot_warnings(caplog):
    with _held_ignored_env_warnings() as held:
        warn_ignored_env_vars(_OidcLike, package="oidc", environ=ENV)
    assert not [r for r in caplog.records if "Ignoring environment variable" in r.getMessage()]
    assert len(held) == 2
    return held


async def test_only_variables_left_in_the_environment_are_reported(caplog):
    caplog.set_level(logging.WARNING)
    held = _boot_warnings(caplog)
    api = FastAPI()
    module_settings_registry(api).register("oidc", _OidcLike)
    imported: list[str] = []
    store = _Store()
    count = await import_from_env_impl(
        api, store, ENV, prefixes=["SM_OIDC_ROLE_MAPPING"], imported=imported
    )
    assert count == 1
    assert imported == ["SM_OIDC_ROLE_MAPPING"]

    _release_unimported(held, imported)
    messages = [r.getMessage() for r in caplog.records]
    assert not any("SM_OIDC_ROLE_MAPPING" in m for m in messages)  # stored, so no contradiction
    assert any("SM_OIDC_CLIENT_ID" in m for m in messages)  # still ignored by the running app


async def test_everything_is_reported_when_nothing_was_imported(caplog):
    caplog.set_level(logging.WARNING)
    held = _boot_warnings(caplog)
    _release_unimported(held, [])
    assert (
        len([r for r in caplog.records if "Ignoring environment variable" in r.getMessage()]) == 2
    )
