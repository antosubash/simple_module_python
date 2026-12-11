"""Per-route rules counted in a real Redis: workers share one budget (#529)."""

from __future__ import annotations

import asyncio
import uuid

from simple_module_core.web.rate_limit import RateSpec
from simple_module_hosting.rate_limit._rate_limit_store import RedisWindowStore


async def test_two_stores_share_one_user_budget(redis_server) -> None:
    # Two stores = two workers; a per-test bucket name keeps xdist workers apart.
    bucket = f"rule:prefix:POST:/api/x:user=alice-{uuid.uuid4().hex}"
    spec = RateSpec(3, 60)
    first = RedisWindowStore.from_url(redis_server)
    second = RedisWindowStore.from_url(redis_server)
    try:
        results = [await first.hit(bucket, spec), await second.hit(bucket, spec)]
        results += [await first.hit(bucket, spec), await second.hit(bucket, spec)]
        other = await second.hit(bucket.replace("alice", "bob"), spec)
    finally:
        await first.reset(bucket)
        await first.aclose()
        await second.aclose()
    assert [r.allowed for r in results] == [True, True, True, False]
    assert 1 <= results[-1].retry_after <= 60
    assert other.allowed


async def test_concurrent_burst_over_100_enforces_shared_counter_without_tripping_circuit(
    redis_server,
) -> None:
    """Over 100 concurrent hits on a healthy Redis must not trip the fallback circuit (#1422)."""
    bucket = f"rule:burst:{uuid.uuid4().hex}"
    limit = 60
    total = 130
    spec = RateSpec(limit, 60)
    store = RedisWindowStore.from_url(redis_server)
    try:
        results = await asyncio.gather(*(store.hit(bucket, spec) for _ in range(total)))
        assert store._down_until == float("-inf")
        assert sum(1 for r in results if r.allowed) == limit
        assert sum(1 for r in results if not r.allowed) == total - limit
        assert sorted(r.count for r in results) == list(range(1, total + 1))
    finally:
        await store.reset(bucket)
        await store.aclose()
