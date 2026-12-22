"""The app's root secret and its retired ones, read without an app.

Public names are re-exported by ``auth.sealed_secrets``.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache

from pydantic import ValidationError
from simple_module_core.settings.dotenv import parse_dotenv

from simple_module_hosting.config.bootstrap_settings import BootstrapSettings

SECRET_ENV = "SM_SECRET_KEY"
PREVIOUS_ENV = "SM_PREVIOUS_SECRET_KEYS"
ADDON_PREVIOUS_ENV = "SM_SECRET_KEY_PREVIOUS"
"""The variable the ``simple_module_*`` add-ons documented before this module
existed: one bare key (commas included) or a JSON list of keys."""


def explicit_secret(boot: BootstrapSettings) -> str:
    """The secret ``boot`` was actually given, or ``""`` for its placeholder default."""
    return boot.secret_key if "secret_key" in boot.model_fields_set else ""


@lru_cache(maxsize=1)
def _dotenv_secret() -> str:
    # Through BootstrapSettings, not parse_dotenv: the key must be byte for byte
    # the one the web process reads, or nothing it sealed would open. The retired
    # keys are passed in empty, so a malformed list cannot hide the current key.
    return explicit_secret(BootstrapSettings(previous_secret_keys=()))


def env_secret() -> str:
    """``SM_SECRET_KEY`` from the environment, else the project ``.env``, else ``""``."""
    # Whitespace-only counts as unset, as ``ensure_secret_key`` treats it.
    process = os.environ.get(SECRET_ENV, "")
    if process.strip():
        return process
    dotenv = _dotenv_secret()
    return dotenv if dotenv.strip() else ""


@lru_cache(maxsize=8)
def _host_previous(_raw_env: str | None) -> tuple[str, ...]:
    # Cached per value of the process variable; the ``.env`` needs a restart.
    try:
        return BootstrapSettings().previous_secret_keys
    except ValidationError as exc:
        if any("previous_secret_keys" in error["loc"] for error in exc.errors()):
            raise RuntimeError(
                f"{PREVIOUS_ENV} must be a comma-separated or JSON list of keys "
                "(its value is not shown)"
            ) from None
        problems = "; ".join(error["msg"] for error in exc.errors(include_input=False))
        raise RuntimeError(
            f"Reading {PREVIOUS_ENV} failed because the bootstrap settings are invalid: {problems}"
        ) from None


@lru_cache(maxsize=1)
def _dotenv_addon_previous() -> str:
    return parse_dotenv().get(ADDON_PREVIOUS_ENV, "")


def _parse_addon_previous(raw: str) -> tuple[str, ...]:
    # Keys are used exactly as given: a secret may start or end with whitespace,
    # and a trimmed one derives another key. Trimming only decides whether
    # anything is configured at all.
    if not raw.strip():
        return ()
    if not raw.lstrip().startswith("["):
        return (raw,)
    try:
        values = json.loads(raw)
    except ValueError:
        values = None
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise RuntimeError(
            f"{ADDON_PREVIOUS_ENV} must be one key or a JSON list of keys (its value is not shown)"
        )
    return tuple(v for v in values if v.strip())


def previous_secrets() -> tuple[str, ...]:
    """The retired secrets the environment still accepts for decryption.

    ``SM_PREVIOUS_SECRET_KEYS``, then the add-ons' ``SM_SECRET_KEY_PREVIOUS``,
    each from the process environment, else the project ``.env``.
    """
    raw = os.environ.get(ADDON_PREVIOUS_ENV)
    addon = _parse_addon_previous(_dotenv_addon_previous() if raw is None else raw)
    return tuple(dict.fromkeys((*_host_previous(os.environ.get(PREVIOUS_ENV)), *addon)))


def clear_env_cache() -> None:
    """Forget every cached ``.env`` read; for tests that swap the project root."""
    for cached in (_dotenv_secret, _host_previous, _dotenv_addon_previous):
        cached.cache_clear()
