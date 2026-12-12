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
            await db.begin()  # The caller already owns this transaction.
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


@pytest.mark.postgres
async def test_user_api_reads_page_and_roles_in_one_statement(app, authenticated_client):
    statements = []

    def record(conn, cursor, statement, *args):
        if "FROM users_user " in " ".join(statement.split()) and (
            "ORDER BY users_user.email" in statement or "count(" in statement.lower()
        ):
            statements.append(statement)

    engine = app.state.sm.db.engine.sync_engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        response = await authenticated_client.get("/api/users/admin")
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert response.status_code == 200
    assert response.json()
    assert len(statements) == 1
    assert "users_user_role" in statements[0]
    assert "count(" not in statements[0].lower()


@pytest.mark.postgres
async def test_list_releases_own_read_but_keeps_caller_transaction(app):
    async with app.state.sm.db.session_factory() as db:
        svc = service(db, app)
        await svc.list_users()
        assert not db.in_transaction()
        async with db.begin():
            await svc.list_users()
            assert db.in_transaction()


@pytest.mark.postgres
async def test_login_releases_connection_before_password_work(app, monkeypatch):
    from types import SimpleNamespace

    from fastapi_users.password import PasswordHelper
    from sqlalchemy import select
    from users.models import User

    async with app.state.sm.db.session_factory() as db:
        email = (
            await db.execute(select(User.email).where(User.hashed_password.is_not(None)).limit(1))
        ).scalar_one()

    pool = app.state.sm.db.engine.pool
    baseline = pool.checkedout()
    checkouts = []

    def verify(*args):
        checkouts.append(pool.checkedout())
        return False, None

    monkeypatch.setattr(PasswordHelper, "verify_and_update", verify)
    async with app.state.sm.db.session_factory() as db:
        manager = service(db, app)._manager
        await manager.authenticate(SimpleNamespace(username=email, password="unused"))
    assert checkouts == [baseline]


@pytest.mark.postgres
async def test_filter_keeps_all_roles_and_counts_only_matching_users(app):
    from _users_admin_support import _make_user

    factory = app.state.sm.db.session_factory
    async with factory() as db:
        await _make_user(db, "both@pool.test", role_names=["user", "admin"])
        await _make_user(db, "none@pool.test")
    async with factory() as db:
        svc = service(db, app)
        items, total = await svc.list_users(search="@pool.test", role_name="admin")
        assert total == 1
        assert [item.roles for item in items] == [["admin", "user"]]
        items, total = await svc.list_users(search="none@pool.test", include_total=False)
        assert total is None
        assert [item.roles for item in items] == [[]]
