"""Base class for DB-backed settings that must not read the environment.

Module and host settings are hydrated from the settings store at boot and
hot-swapped through ``settings.module_settings.reload.apply_changes_and_reload``. The DB is
meant to be the only source of truth for them.

Subclassing ``BaseSettings`` and simply omitting ``env_prefix`` does **not**
achieve that. pydantic-settings still installs its env source; without a
prefix it resolves each field from the bare, case-insensitive *field name*.
So a class with a ``password`` field reads ``$password``, one with a
``backend`` field reads ``$backend``, and one with a ``base_url`` field reads
``$base_url`` — names generic enough that an unrelated component setting them
silently reconfigures the app, and the DB is the source of truth only when
nobody happens to have them in the environment. That was GH #283, reported
against ``background_tasks`` but true of every bundled settings class.

``DbBackedSettings`` drops the env, dotenv and secrets sources, leaving only
values passed to the constructor. Settings that genuinely must be readable
before any DB row exists — ``BackgroundTasksSettings``, whose broker URL a
worker process needs and which the production validator rejects at the
localhost default — subclass ``BaseSettings`` directly *and* declare an
explicit ``env_prefix``, so the names they read are namespaced and documented.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from typing import ClassVar

from pydantic import PrivateAttr
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

logger = logging.getLogger(__name__)

__all__ = ["DbBackedSettings", "warn_ignored_env_vars"]


class DbBackedSettings(BaseSettings):
    """A ``BaseSettings`` whose values come from the constructor and the DB only."""

    model_config = SettingsConfigDict(extra="ignore")

    # Env var names (uppercase) intentionally consumed by this settings class
    # (e.g. import-time defaults or sibling bootstrap helpers) so
    # ``warn_ignored_env_vars`` does not falsely flag them as dead.
    consumed_env_vars: ClassVar[frozenset[str]] = frozenset()
    _lenient_dropped_fields: dict[str, str] = PrivateAttr(default_factory=dict)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Init args only — no env, no ``.env``, no Docker secrets files."""
        return (init_settings,)

    def on_lenient_drop(self, dropped: Mapping[str, str]) -> None:
        """React when lenient hydration drops stored fields that failed to parse or validate.

        ``dropped`` maps each ignored field name to its error type (for example a
        validation error type or ``"parse_json"``). Override this to fail closed
        when dropping a security-restriction field would otherwise widen access,
        while still letting the app boot so an admin can fix the stored settings.
        """
        del dropped


def _ignored_env_prefixes(cls: type[BaseSettings], package: str | None) -> tuple[str, ...]:
    configured = cls.model_config.get("env_prefix")
    if isinstance(configured, str) and configured.strip():
        return (configured.strip().upper(),)
    if not package:
        return ()
    normalized = package.strip().replace("-", "_").upper()
    if not normalized:
        return ()
    if normalized.startswith("SM_") and len(normalized) > 3:
        return (f"{normalized}_", f"SM_{normalized}_")
    return (f"SM_{normalized}_",)


def warn_ignored_env_vars(
    cls: type[BaseSettings],
    *,
    package: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> list[str]:
    """Log one warning per leftover env var matching a ``DbBackedSettings`` prefix.

    Never logs env var values. Returns the matched variable names in sorted order.
    Non-``DbBackedSettings`` classes and subclasses with neither ``env_prefix`` nor
    a ``package`` name are ignored so bare process vars (``PATH``, ``PASSWORD``)
    never trigger false positives.
    """
    if not (isinstance(cls, type) and issubclass(cls, DbBackedSettings)):
        return []
    prefixes = _ignored_env_prefixes(cls, package)
    if not prefixes:
        return []

    field_lookup: dict[str, str] = {}
    for name, info in cls.model_fields.items():
        field_lookup[name.upper()] = name
        if isinstance(info.alias, str) and info.alias:
            field_lookup[info.alias.upper()] = name

    consumed = {
        name.strip().upper()
        for name in getattr(cls, "consumed_env_vars", ())
        if isinstance(name, str) and name.strip()
    }

    env = os.environ if environ is None else environ
    warned: list[str] = []
    for env_key in sorted(env):
        upper_key = env_key.upper()
        if upper_key in consumed:
            continue
        matched_prefix = next(
            (p for p in prefixes if upper_key.startswith(p) and len(upper_key) > len(p)),
            None,
        )
        if matched_prefix is None:
            continue
        suffix = upper_key[len(matched_prefix) :]
        field_name = field_lookup.get(suffix)
        if package and field_name:
            target = f"{package}.{field_name}"
        elif field_name:
            target = f"{cls.__name__}.{field_name}"
        elif package:
            target = f"{package} ({cls.__name__})"
        else:
            target = cls.__name__
        logger.warning(
            "Ignoring environment variable %s: %s is DB-backed and does not read "
            "the environment; configure %s in the database instead.",
            env_key,
            cls.__name__,
            target,
        )
        warned.append(env_key)
    return warned
