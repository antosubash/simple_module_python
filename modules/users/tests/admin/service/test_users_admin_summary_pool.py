"""PostgreSQL checkout limits for admin user summaries."""

import asyncio

import pytest
from _users_admin_support import _summary_service as service
from sqlalchemy import event
from users.admin import summary_cache


@pytest.mark.postgres
async def test_cold_summaries_share_the_list_connection(
    app, settings, monkeypatch, authenticated_client
):
    from simple_module_db import init_db

    state = init_db(settings.database_url, pool_size=1, max_overflow=0, pool_timeout=1)
    monkeypatch.setattr(app.state.sm.db, "session_factory", state.session_factory)
    cache = summary_cache._cache(app)
    cache.forget()
    try:
        async with state.session_factory() as db:
            svc = service(db, app)
            _, total = await svc.list_users()
            assert total
            assert await svc.list_roles()
            assert (await svc.count_user_states())["active"]
            assert not cache.slots
        response = await authenticated_client.get("/admin/users/", headers={"X-Inertia": "true"})
        assert response.status_code == 200
        assert response.json()["props"]["pagination"]["total"] == total
        assert len(cache.slots) == 2
    finally:
        await state.engine.dispose()


@pytest.mark.postgres
@pytest.mark.parametrize("method", ["list_roles", "count_user_states"])
async def test_concurrent_summary_misses_share_one_checkout(app, method):
    state = app.state.sm.db
    summary_cache._cache(app).forget()
    checkouts = 0

    def record(*args):
        nonlocal checkouts
        checkouts += 1

    async def read():
        async with state.session_factory() as db:
            return await getattr(service(db, app), method)()

    event.listen(state.engine.sync_engine, "checkout", record)
    try:
        results = await asyncio.gather(*(read() for _ in range(6)))
    finally:
        event.remove(state.engine.sync_engine, "checkout", record)
    assert all(result == results[0] for result in results)
    assert checkouts == 1
