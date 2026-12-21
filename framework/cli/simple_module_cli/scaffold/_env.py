"""Shared helpers for editing dotenv-style files at scaffold time."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

__all__ = ["app_multi_tenant", "env_values", "resolve_module_tenancy", "set_env_key"]

_TENANCY_KEY = "SM_MULTI_TENANT"
_TRUTHY = frozenset({"1", "true", "yes", "on"})


def set_env_key(text: str, key: str, value: str) -> str:
    """Replace or append ``KEY=VALUE`` in an env-style file body."""
    lines = [ln for ln in text.splitlines() if not ln.startswith(f"{key}=")]
    lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"


def env_values(text: str) -> dict[str, str]:
    """Parse the ``KEY=VALUE`` lines of an env-style file body (comments skipped)."""
    lines = text.splitlines()
    pairs = (ln.split("=", 1) for ln in lines if "=" in ln and not ln.lstrip().startswith("#"))
    return {key.strip(): value for key, value in pairs}


def app_multi_tenant(app_root: Path | None, environ: Mapping[str, str] | None = None) -> bool:
    """Whether the app turns multi-tenancy on, read from where the app would.

    The first non-empty ``SM_MULTI_TENANT`` wins: the process environment, then
    the app root's ``.env``, then its ``.env.example``. Off when none sets it.
    """
    environ = os.environ if environ is None else environ
    candidates = [environ.get(_TENANCY_KEY, "")]
    if app_root is not None:
        for name in (".env", ".env.example"):
            path = app_root / name
            if path.is_file():
                candidates.append(
                    env_values(path.read_text(encoding="utf-8")).get(_TENANCY_KEY, "")
                )
    raw = next((value.strip() for value in candidates if value.strip()), "")
    return raw.strip("\"'").lower() in _TRUTHY


def resolve_module_tenancy(
    flag: bool | None, app_root: Path | None, environ: Mapping[str, str] | None = None
) -> tuple[bool, bool]:
    """``(module_is_tenant_scoped, app_is_multi_tenant)`` for ``smpy create-module``.

    An explicit ``--tenancy`` / ``--no-tenancy`` wins; without one the module
    follows the app.
    """
    app = app_multi_tenant(app_root, environ)
    return (app if flag is None else flag), app
