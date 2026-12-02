"""UTC helpers preserve aware values, interpret naive values as UTC, and allow test clocks."""

from __future__ import annotations

import asyncio
import contextvars
from datetime import UTC, datetime, timedelta, timezone, tzinfo

import pytest
from simple_module_core.runtime.datetimes import aware, reset_clock, set_clock, utcnow


class _NullOffsetTz(tzinfo):
    """A ``tzinfo`` whose ``utcoffset()`` returns ``None`` (effectively naive)."""

    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        return None

    def dst(self, dt: datetime | None) -> timedelta | None:
        return None

    def tzname(self, dt: datetime | None) -> str | None:
        return None


def test_naive_is_utc_and_aware_keeps_its_offset():
    naive = datetime(2026, 1, 1)
    assert aware(naive) == datetime(2026, 1, 1, tzinfo=UTC)
    offset = naive.replace(tzinfo=timezone(timedelta(hours=2)))
    assert aware(offset) is offset


def test_utcnow_is_current_aware_utc():
    before = datetime.now(UTC)
    value = utcnow()
    assert before <= value <= datetime.now(UTC)
    assert value.tzinfo is UTC


def test_set_clock_overrides_and_reset_restores():
    fixed = datetime(2026, 5, 1, 8, 30, tzinfo=UTC)
    token = set_clock(lambda: fixed)
    try:
        assert utcnow() == fixed
        assert utcnow().tzinfo is UTC
    finally:
        reset_clock(token)
    assert utcnow() != fixed


def test_set_clock_normalizes_non_utc_and_rejects_naive():
    plus_two = datetime(2026, 5, 1, 10, 30, tzinfo=timezone(timedelta(hours=2)))
    token = set_clock(lambda: plus_two)
    try:
        value = utcnow()
        assert value == datetime(2026, 5, 1, 8, 30, tzinfo=UTC)
        assert value.tzinfo is UTC
    finally:
        reset_clock(token)

    naive_token = set_clock(lambda: datetime(2026, 5, 1, 8, 30))
    try:
        with pytest.raises(ValueError, match="timezone-aware"):
            utcnow()
    finally:
        reset_clock(naive_token)

    null_offset_token = set_clock(lambda: datetime(2026, 5, 1, 8, 30, tzinfo=_NullOffsetTz()))
    try:
        with pytest.raises(ValueError, match="timezone-aware"):
            utcnow()
    finally:
        reset_clock(null_offset_token)


@pytest.mark.parametrize("env", ["production", "staging", "PROD"])
def test_set_clock_refuses_non_dev_environments(monkeypatch: pytest.MonkeyPatch, env: str):
    monkeypatch.setenv("SM_ENVIRONMENT", env)
    with pytest.raises(RuntimeError, match="SM_ENVIRONMENT"):
        set_clock(lambda: datetime(2026, 1, 1, tzinfo=UTC))
    # Clearing/resetting is always permitted.
    set_clock(None)
    reset_clock()


@pytest.mark.parametrize("env", ["development", "testing"])
def test_set_clock_allowed_in_non_prod_environments(monkeypatch: pytest.MonkeyPatch, env: str):
    monkeypatch.setenv("SM_ENVIRONMENT", env)
    fixed = datetime(2026, 6, 1, tzinfo=UTC)
    token = set_clock(lambda: fixed)
    try:
        assert utcnow() == fixed
    finally:
        reset_clock(token)


async def test_clock_override_is_contextvar_isolated():
    t_a = datetime(2026, 1, 1, tzinfo=UTC)
    t_b = datetime(2026, 2, 2, tzinfo=UTC)

    async def reader(target: datetime) -> datetime:
        token = set_clock(lambda: target)
        try:
            await asyncio.sleep(0)
            return utcnow()
        finally:
            reset_clock(token)

    got_a, got_b = await asyncio.gather(reader(t_a), reader(t_b))
    assert got_a == t_a
    assert got_b == t_b

    # Separate copy_context does not leak into the parent context.
    ctx = contextvars.copy_context()
    ctx.run(set_clock, lambda: t_a)
    assert ctx.run(utcnow) == t_a
    assert utcnow() != t_a
