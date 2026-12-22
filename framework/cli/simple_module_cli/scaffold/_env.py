"""Shared helpers for editing dotenv-style files at scaffold time."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path

__all__ = [
    "app_multi_tenant",
    "env_values",
    "find_env_root",
    "resolve_module_tenancy",
    "set_env_key",
]

_TENANCY_KEY = "SM_MULTI_TENANT"
_ENV_FILES = (".env", ".env.example")
# What pydantic accepts as true, so the CLI agrees with the running app.
_TRUTHY = frozenset({"1", "true", "t", "yes", "y", "on"})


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


def _dotenv_value(text: str, key: str) -> str:
    """``key`` from dotenv text, accepting the ``export KEY=value`` form too."""
    values = env_values(text)
    return values.get(key) or values.get(f"export {key}", "")


def find_env_root(start: Path) -> Path | None:
    """Nearest ancestor of ``start`` (inclusive) with an env file; stops at a ``.git``.

    Finds the root of any scaffolded app: a ``--flat`` one has no uv workspace.
    """
    current = start.resolve()
    for candidate in (current, *current.parents):
        if any((candidate / name).is_file() for name in _ENV_FILES):
            return candidate
        if (candidate / ".git").exists():
            return None
    return None


def app_multi_tenant(app_root: Path | None, environ: Mapping[str, str] | None = None) -> bool:
    """Whether the app turns multi-tenancy on, read from where the app would.

    The first non-empty ``SM_MULTI_TENANT`` wins: the process environment, then
    the app root's ``.env``, then its ``.env.example``. Off when none sets it.
    """
    environ = os.environ if environ is None else environ
    candidates = [environ.get(_TENANCY_KEY, "")]
    if app_root is not None:
        for name in _ENV_FILES:
            path = app_root / name
            if path.is_file():
                candidates.append(_dotenv_value(path.read_text(encoding="utf-8"), _TENANCY_KEY))
    raw = next((value.strip() for value in candidates if value.strip()), "")
    return re.split(r"\s#", raw, maxsplit=1)[0].strip().strip("\"'").lower() in _TRUTHY


def resolve_module_tenancy(
    flag: bool | None, app_root: Path | None, environ: Mapping[str, str] | None = None
) -> tuple[bool, bool]:
    """``(module_is_tenant_scoped, app_is_multi_tenant)`` for ``smpy create-module``.

    An explicit ``--tenancy`` / ``--no-tenancy`` wins; without one the module
    follows the app.
    """
    app = app_multi_tenant(app_root, environ)
    return (app if flag is None else flag), app
