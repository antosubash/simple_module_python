"""Env-only settings read before the database is available.

What is left here is what cannot come from the database without a
chicken-and-egg problem, plus the two facts about the *process* rather than
the deployment:

- ``database_url`` opens the database, so it cannot be stored in it.
- ``modules_enabled`` decides which modules load, and the settings module is
  itself one of them.
- ``environment``, ``debug`` and ``vite_dev_url`` describe how this process
  was launched, not how the application is configured.

Everything else moved to :class:`~simple_module_hosting.config.host_settings.HostSettings`
and is read from the DB by ``_preapp_config.merge_host_settings`` before
``create_app`` builds anything. Env still wins over a DB value.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from simple_module_core.cache._types import VALID_CACHE_STORES
from simple_module_core.settings.dotenv import absolutize_sqlite_url, find_env_file
from simple_module_core.settings.environments import NON_PROD_ENVIRONMENTS

PLACEHOLDER_SECRET_KEY = "change-me-in-production"


class BootstrapSettings(BaseSettings):
    """Pre-DB bootstrap environment knobs."""

    model_config = SettingsConfigDict(
        env_prefix="SM_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    def __init__(self, **values: Any) -> None:
        # Discover the project `.env` per instantiation (a handful of stat
        # calls), never at import time: a process may import this module and
        # only later chdir or set SM_PROJECT_ROOT. Only when the caller
        # hasn't already decided — a plain `dict.setdefault(k, find_env_file())`
        # would evaluate find_env_file() unconditionally as part of the call,
        # even when `_env_file` is already in `values`, paying for a walk it
        # throws away. This also has to preserve pydantic-settings' documented
        # `_env_file=None` idiom ("load no .env file at all") rather than
        # silently overriding it.
        if "_env_file" not in values:
            values["_env_file"] = find_env_file()
        env_file = values["_env_file"]
        super().__init__(**values)
        # Anchor discovery is independent of whether an env file is loaded:
        # a caller passing `_env_file=None` still needs relative sqlite paths
        # anchored at the discovered project root, not the process cwd —
        # otherwise that idiom would silently point sqlite at whatever
        # directory happened to be cwd. The same discovered path anchors
        # relative sqlite paths below, so the env values and the sqlite
        # anchor can never come from two different projects.
        anchor = (
            Path(env_file).parent if isinstance(env_file, (str, Path)) else find_env_file().parent
        )
        self.database_url = absolutize_sqlite_url(self.database_url, anchor=anchor)

    database_url: str = "sqlite+aiosqlite:///./app.db"

    environment: str = "development"
    secret_key: str = PLACEHOLDER_SECRET_KEY
    previous_secret_keys: Annotated[tuple[str, ...], NoDecode] = ()
    """Optional retired signing secrets (``SM_PREVIOUS_SECRET_KEYS``, JSON array
    or comma-separated) accepted for verification only during key rotation."""
    vite_dev_url: str = "http://localhost:5050"
    debug: bool = False

    modules_enabled: list[str] | None = None

    redis_url: str | None = None
    """Optional Redis for the shared rate limiter (``SM_REDIS_URL``). Env only —
    it carries credentials and the limiter is built before the DB is read. Unset
    means per-worker in-process counters."""

    cache_store: str = "auto"
    """Cache store selector (``SM_CACHE_STORE``): ``auto``, ``memory``,
    ``database``, ``redis``, ``failover``, or ``discard``."""
    cache_prefix: str = ""
    """Optional namespace prefix prepended to every cache key (``SM_CACHE_PREFIX``)."""
    cache_failover_stores: Annotated[tuple[str, ...], NoDecode] = ()
    """Ordered store names for ``SM_CACHE_STORE=failover`` (``SM_CACHE_FAILOVER_STORES``,
    JSON array or comma-separated)."""

    in_process_scheduler: bool = False
    """Opt-in in-process periodic scheduler (``SM_IN_PROCESS_SCHEDULER``). Off by
    default; production refuses enabling it with ``InProcessLeaseBackend``."""

    @field_validator("previous_secret_keys", mode="before")
    @classmethod
    def _parse_previous_secret_keys(cls, value: Any) -> tuple[str, ...]:
        if value is None:
            return ()
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return ()
            if stripped.startswith("["):
                parsed = json.loads(stripped)
                if not isinstance(parsed, list):
                    raise ValueError("previous_secret_keys JSON value must be a list of strings")
                items: Any = parsed
            else:
                return tuple(part.strip() for part in stripped.split(",") if part.strip())
        else:
            items = value
        # Preserve exact bytes for JSON arrays and programmatic sequences so
        # rotating a whitespace-bearing secret_key keeps existing links valid.
        return tuple(item for item in items if isinstance(item, str) and item.strip())

    @field_validator("cache_store", mode="before")
    @classmethod
    def _validate_cache_store(cls, value: Any) -> str:
        if value is None:
            return "auto"
        normalized = str(value).strip().lower()
        if normalized not in VALID_CACHE_STORES:
            raise ValueError(
                f"SM_CACHE_STORE must be one of {sorted(VALID_CACHE_STORES)}, got {value!r}"
            )
        return normalized

    @field_validator("cache_failover_stores", mode="before")
    @classmethod
    def _parse_cache_failover_stores(cls, value: Any) -> tuple[str, ...]:
        if value is None:
            return ()
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return ()
            if stripped.startswith("["):
                items = json.loads(stripped)
            else:
                items = [part.strip() for part in stripped.split(",") if part.strip()]
        elif isinstance(value, (list, tuple)):
            items = list(value)
        else:
            raise ValueError("cache_failover_stores must be a list of store names")
        if not isinstance(items, list):
            raise ValueError("cache_failover_stores JSON value must be a list of strings")
        allowed = VALID_CACHE_STORES - {"auto", "failover"}
        out: list[str] = []
        for item in items:
            if not isinstance(item, str) or not item.strip():
                raise ValueError("cache_failover_stores entries must be non-empty strings")
            normalized = item.strip().lower()
            if normalized not in allowed:
                raise ValueError(
                    f"Invalid cache failover store {item!r}; expected one of {sorted(allowed)}"
                )
            out.append(normalized)
        return tuple(out)

    @property
    def is_development(self) -> bool:
        return self.environment == "development"

    @model_validator(mode="after")
    def _forbid_placeholder_secret_in_production(self) -> BootstrapSettings:
        """Reject the shipped placeholder in production.

        Only fires when the key was *explicitly* supplied as the placeholder.
        An absent key is valid now — ``ensure_secret_key`` generates one and
        persists it, so a production boot no longer fails just because nobody
        set this, which used to happen before the operator could ever reach
        the setup wizard.

        ``model_fields_set`` is what separates the two: pydantic-settings
        records env-sourced fields there, so an unset key leaves it out while
        ``SM_SECRET_KEY=change-me-in-production`` puts it in. ``create_app``
        makes the same check against the *resolved* key, covering callers that
        build Settings themselves.
        """
        if (
            self.environment not in NON_PROD_ENVIRONMENTS
            and "secret_key" in self.model_fields_set
            and self.secret_key == PLACEHOLDER_SECRET_KEY
        ):
            raise ValueError(
                f"SM_SECRET_KEY must be set to a non-default value when "
                f"SM_ENVIRONMENT={self.environment!r}. Generate one with "
                "`python -c 'import secrets; print(secrets.token_urlsafe(48))'`."
            )
        if (
            self.environment not in NON_PROD_ENVIRONMENTS
            and PLACEHOLDER_SECRET_KEY in self.previous_secret_keys
        ):
            raise ValueError(
                f"SM_PREVIOUS_SECRET_KEYS must not contain the placeholder secret when "
                f"SM_ENVIRONMENT={self.environment!r}."
            )
        return self
