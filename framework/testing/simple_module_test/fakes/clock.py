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
from simple_module_core.runtime.datetimes import Clock, reset_clock, set_clock, utcnow


def _require_utc(value: datetime | str) -> datetime:
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    if parsed.tzinfo is None:
        raise ValueError("TestClock requires a timezone-aware datetime")
    return parsed.astimezone(UTC)


class TestClock:
    """Controllable UTC clock for time-sensitive tests."""

    __test__ = False

    def __init__(self) -> None:
        self._frozen: datetime | None = None
        self._token: Token[Clock | None] | None = None

    @property
    def now(self) -> datetime:
        """Current frozen UTC instant, or live UTC wall-clock time if unfrozen."""
        return self._frozen if self._frozen is not None else utcnow()

    def timestamp(self) -> float:
        """POSIX timestamp in seconds for ``self.now`` (for float-clock callables)."""
        return self.now.timestamp()

    def freeze(self, dt: datetime | str | None = None) -> datetime:
        """Freeze ``utcnow()`` at *dt* (default: current UTC time)."""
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
        if self._token is not None:
            reset_clock(self._token)
            self._token = None

    def _read(self) -> datetime:
        assert self._frozen is not None
        return self._frozen


@pytest.fixture
def clock() -> Iterator[TestClock]:
    """Yield a :class:`TestClock` wired into ``simple_module_core.runtime.datetimes.utcnow``.

    Automatically resets to live time when the test finishes.
    """
    tc = TestClock()
    try:
        yield tc
    finally:
        tc.reset()


__all__ = ["TestClock", "clock"]
