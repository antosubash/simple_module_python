"""Controllable UTC clock fixture wired into ``simple_module_core.runtime.datetimes``.

Replaces ad-hoc ``_Clock`` helpers and ``freezegun`` monkeypatches. Never
patches ``time.monotonic``: code that accepts a float clock callable (such as
``InProcessLeaseBackend`` or ``InProcessWindowStore``) can pass
``clock.timestamp``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextvars import Token
from datetime import UTC, datetime, timedelta

import pytest
from simple_module_core.runtime.datetimes import (
    Clock,
    assert_clock_override_allowed,
    reset_clock,
    set_clock,
    utcnow,
)


def _require_utc(value: datetime | str) -> datetime:
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("TestClock requires a timezone-aware datetime")
    return parsed.astimezone(UTC)


class TestClock:
    """Controllable UTC clock for time-sensitive tests."""

    __test__ = False

    def __init__(self) -> None:
        self._frozen: datetime | None = None
        self._token: Token[Clock | None] | None = None
        self._fixture_managed: bool = False

    def _install(self) -> None:
        """Bind this clock in the caller's context (used by the ``clock`` fixture)."""
        if self._token is None:
            self._token = set_clock(self._read)
        self._fixture_managed = True

    def _uninstall(self) -> None:
        """Tear down the fixture-owned binding in the same context that installed it."""
        self._frozen = None
        self._fixture_managed = False
        if self._token is not None:
            reset_clock(self._token)
            self._token = None

    @property
    def now(self) -> datetime:
        """Current frozen UTC instant, or live UTC wall-clock time if unfrozen."""
        return self._frozen if self._frozen is not None else utcnow()

    def timestamp(self) -> float:
        """POSIX timestamp in seconds for ``self.now`` (for float-clock callables)."""
        return self.now.timestamp()

    def freeze(self, dt: datetime | str | None = None) -> datetime:
        """Freeze ``utcnow()`` at *dt* (default: current UTC time)."""
        assert_clock_override_allowed()
        target = _require_utc(dt) if dt is not None else (self._frozen or datetime.now(UTC))
        if self._token is None:
            self._token = set_clock(self._read)
        self._frozen = target
        return target

    def advance(
        self,
        delta_or_seconds: timedelta | int | float = 0,
        *,
        seconds: float = 0,
        minutes: float = 0,
        hours: float = 0,
        days: float = 0,
    ) -> datetime:
        """Move the frozen clock forward (freezing at now first if not yet frozen)."""
        if self._frozen is None:
            self.freeze()
        step = (
            delta_or_seconds
            if isinstance(delta_or_seconds, timedelta)
            else timedelta(seconds=delta_or_seconds)
        )
        step += timedelta(seconds=seconds, minutes=minutes, hours=hours, days=days)
        assert self._frozen is not None
        self._frozen = self._frozen + step
        return self._frozen

    def reset(self) -> None:
        """Restore live wall-clock time."""
        self._frozen = None
        if not self._fixture_managed and self._token is not None:
            reset_clock(self._token)
            self._token = None

    def _read(self) -> datetime:
        return self._frozen if self._frozen is not None else datetime.now(UTC)


@pytest.fixture
def clock() -> Iterator[TestClock]:
    """Yield a :class:`TestClock` wired into ``simple_module_core.runtime.datetimes.utcnow``.

    Installs and resets the ``ContextVar`` binding in the fixture's own context
    so ``async def`` tests can call ``clock.freeze()`` and ``clock.reset()``
    freely without cross-context token reset errors.
    """
    tc = TestClock()
    tc._install()
    try:
        yield tc
    finally:
        tc._uninstall()


__all__ = ["TestClock", "clock"]
