"""Tests for ``FakeCache`` and the ``fake_cache`` pytest fixture."""

from __future__ import annotations

from simple_module_core.cache.manager import get_cache_manager
from simple_module_test import FakeCache


async def test_fake_cache_fixture_records_and_respects_clock(fake_cache: FakeCache, clock) -> None:
    clock.freeze("2026-06-01T12:00:00+00:00")
    assert get_cache_manager() is fake_cache.manager

    assert await fake_cache.repo.get("k") is None
    fake_cache.assert_miss("k")
    misses_before = len(fake_cache.misses)

    await fake_cache.repo.put("k", {"n": 1}, ttl=10)
    fake_cache.assert_put("k")
    await fake_cache.assert_has("k")
    assert fake_cache.hits == []
    assert len(fake_cache.misses) == misses_before
    assert await fake_cache.repo.get("k") == {"n": 1}
    fake_cache.assert_hit("k")

    clock.advance(seconds=11)
    await fake_cache.assert_missing("k")
    assert len(fake_cache.misses) == misses_before
    await fake_cache.repo.forget("k")
    assert fake_cache.forgets
    await fake_cache.drain()
