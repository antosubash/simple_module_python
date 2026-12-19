"""UTC timestamps, optional test clock override, and naive-value normalization."""

from __future__ import annotations

import os
from collections.abc import Callable
from contextvars import ContextVar, Token
from datetime import UTC, datetime

from simple_module_core.settings.environments import NON_PROD_ENVIRONMENTS

Clock = Callable[[], datetime]

_clock_override: ContextVar[Clock | None] = ContextVar("sm_clock_override", default=None)


def utcnow() -> datetime:
    """Return the current UTC timestamp, or the active test clock override."""
    override = _clock_override.get()
    if override is None:
        return datetime.now(UTC)
    value = override()
    if value.tzinfo is UTC:
        return value
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Clock override must return a timezone-aware datetime")
    return value.astimezone(UTC)


def assert_clock_override_allowed() -> None:
    """Raise ``RuntimeError`` when ``SM_ENVIRONMENT`` is outside non-prod environments."""
    env = (os.environ.get("SM_ENVIRONMENT") or "development").strip().lower()
    if env not in NON_PROD_ENVIRONMENTS:
        raise RuntimeError(
            f"Cannot override utcnow() when SM_ENVIRONMENT={env!r}; "
            "clock overrides are only permitted in development and testing."
        )


def set_clock(clock: Clock | None) -> Token[Clock | None]:
    """Install a ``ContextVar``-scoped override for :func:`utcnow`.

    Passing ``None`` clears the override in the current context. Refuses
    activation outside ``NON_PROD_ENVIRONMENTS`` (e.g. ``SM_ENVIRONMENT=production``).
    """
    if clock is not None:
        assert_clock_override_allowed()
    return _clock_override.set(clock)


def is_clock_overridden() -> bool:
    """Return ``True`` when a test clock override is active in this context."""
    return _clock_override.get() is not None


def reset_clock(token: Token[Clock | None] | None = None) -> None:
    """Restore the previous clock override (from ``token``) or clear it."""
    if token is not None:
        _clock_override.reset(token)
    else:
        _clock_override.set(None)


def aware(value: datetime) -> datetime:
    """Interpret a naive value as UTC; preserve an existing timezone."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


__all__ = [
    "Clock",
    "assert_clock_override_allowed",
    "aware",
    "is_clock_overridden",
    "reset_clock",
    "set_clock",
    "utcnow",
]
