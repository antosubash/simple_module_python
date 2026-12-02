"""Tests for the ``clock`` fixture and :class:`TestClock`."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta, timezone, tzinfo

import pytest
from simple_module_core.runtime.datetimes import utcnow
from simple_module_test import TestClock


class _NullOffsetTz(tzinfo):
    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        return None

    def dst(self, dt: datetime | None) -> timedelta | None:
        return None

    def tzname(self, dt: datetime | None) -> str | None:
        return None


def test_freeze_advance_and_reset(clock: TestClock) -> None:
    t0 = datetime(2026, 3, 15, 10, 0, tzinfo=UTC)
    assert clock.freeze(t0) == t0
    assert clock.now == t0
    assert utcnow() == t0
    assert clock.timestamp() == t0.timestamp()

    assert clock.advance(30) == t0 + timedelta(seconds=30)
    assert utcnow() == t0 + timedelta(seconds=30)

    assert clock.advance(timedelta(minutes=2), hours=1, days=1) == (
        t0 + timedelta(days=1, hours=1, minutes=2, seconds=30)
    )
    assert utcnow() == clock.now

    frozen_before_reset = clock.now
    clock.reset()
    before = datetime.now(UTC)
    live = utcnow()
    after = datetime.now(UTC)
    assert live != frozen_before_reset
    assert before <= live <= after


def test_freeze_accepts_iso_string_and_non_utc_offset(clock: TestClock) -> None:
    assert clock.freeze("2026-07-04T12:00:00Z") == datetime(2026, 7, 4, 12, 0, tzinfo=UTC)
    assert utcnow().tzinfo is UTC

    plus_three = datetime(2026, 7, 4, 15, 0, tzinfo=timezone(timedelta(hours=3)))
    assert clock.freeze(plus_three) == datetime(2026, 7, 4, 12, 0, tzinfo=UTC)
    assert utcnow().tzinfo is UTC


def test_freeze_rejects_naive_datetimes(clock: TestClock) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        clock.freeze(datetime(2026, 1, 1, 12, 0))
    with pytest.raises(ValueError, match="timezone-aware"):
        clock.freeze("2026-01-01T12:00:00")
    with pytest.raises(ValueError, match="timezone-aware"):
        clock.freeze(datetime(2026, 1, 1, 12, 0, tzinfo=_NullOffsetTz()))


def test_advance_before_freeze_auto_freezes(clock: TestClock) -> None:
    before = datetime.now(UTC)
    advanced = clock.advance(hours=2)
    assert advanced >= before + timedelta(hours=2)
    assert utcnow() == advanced


def test_freeze_default_captures_current_utc(clock: TestClock) -> None:
    before = datetime.now(UTC)
    frozen = clock.freeze()
    after = datetime.now(UTC)
    assert before <= frozen <= after
    assert utcnow() == frozen
    # Calling freeze() with no argument while already frozen keeps the frozen instant.
    assert clock.freeze() == frozen


def test_clock_refuses_production_environment(
    clock: TestClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SM_ENVIRONMENT", "production")
    with pytest.raises(RuntimeError, match="SM_ENVIRONMENT"):
        clock.freeze(datetime(2026, 1, 1, tzinfo=UTC))


def test_clock_never_monkeypatches_time_monotonic(clock: TestClock) -> None:
    real_monotonic = time.monotonic
    clock.freeze(datetime(2026, 1, 1, tzinfo=UTC))
    clock.advance(days=365)
    assert time.monotonic is real_monotonic


def test_clock_teardown_part_1_freezes_without_explicit_reset(clock: TestClock) -> None:
    clock.freeze(datetime(2020, 1, 1, tzinfo=UTC))
    assert utcnow() == datetime(2020, 1, 1, tzinfo=UTC)


def test_clock_teardown_part_2_sees_live_time() -> None:
    assert utcnow() != datetime(2020, 1, 1, tzinfo=UTC)


async def test_clock_freeze_in_async_test_tears_down_cleanly(clock: TestClock) -> None:
    frozen = datetime(2026, 4, 1, 9, 0, tzinfo=UTC)
    clock.freeze(frozen)
    await asyncio.sleep(0)
    assert utcnow() == frozen
    clock.advance(minutes=10)
    assert utcnow() == frozen + timedelta(minutes=10)
    # Intentionally do not call clock.reset(): fixture teardown must succeed.


async def test_clock_reset_in_parent_lets_child_task_read_live_utc(clock: TestClock) -> None:
    frozen = datetime(2020, 1, 1, tzinfo=UTC)
    clock.freeze(frozen)
    started = asyncio.Event()
    release = asyncio.Event()

    async def _child() -> tuple[datetime, datetime]:
        first = utcnow()
        started.set()
        await release.wait()
        return first, utcnow()

    task = asyncio.create_task(_child())
    await started.wait()
    clock.reset()
    release.set()

    before_reset, after_reset = await task
    assert before_reset == frozen
    assert after_reset != frozen
    assert abs((after_reset - datetime.now(UTC)).total_seconds()) < 5
