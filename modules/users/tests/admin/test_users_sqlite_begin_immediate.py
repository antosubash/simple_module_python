"""GH #1407: File-backed SQLite BEGIN IMMEDIATE regressions on admin and auth routes."""

from __future__ import annotations

from _users_admin_support import _make_user
from _users_app_builders import _build_users_app, _client, _login
from permissions.grants.source import clear_grants_cache
from permissions.models import UserPermission
from simple_module_db.engine.transaction import finalize_session
from sqlalchemy import select
from users.accounts.provider import (
    SESSION_ID_KEY,
    SESSION_VERSION_KEY,
    UsersAuthProvider,
    clear_session_version_cache,
)
from users.core.roles_cache import forget_roles_cache
from users.models import User


async def _seed_user(app, email: str, role_name: str = "user") -> User:
    async with app.state.sm.db.session_factory() as db:
        return await _make_user(db, email, role_names=[role_name])


async def _grant_direct_permission(app, user: User, key: str) -> None:
    async with app.state.sm.db.session_factory() as db:
        db.add(UserPermission(user_id=user.id, permission_key=key))
        await finalize_session(db)


async def test_edit_page_succeeds_on_file_sqlite_with_cold_roles_cache(tmp_path, monkeypatch):
    """Clearing the roles cache must not deadlock the user edit route on file-backed SQLite."""
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'edit_roles.db'}"
    app, ctx = await _build_users_app(monkeypatch, allow_signup=False, database_url=db_url)
    try:
        await _seed_user(app, "edit-admin@example.com", role_name="admin")
        target = await _seed_user(app, "target@example.com")
        forget_roles_cache(app)

        login = await _login(app, "127.0.0.1", "edit-admin@example.com", "SecurePass1!")
        assert login.status_code == 204
        async with _client(app, "127.0.0.1") as client:
            client.cookies.update(login.cookies)
            response = await client.get(f"/admin/users/{target.id}")
            assert response.status_code == 200
            assert "&quot;roles&quot;" in response.text or '"roles"' in response.text
            assert "user" in response.text
    finally:
        await ctx.__aexit__(None, None, None)
        await app.state.sm.db.engine.dispose()


async def test_delegated_admin_cannot_modify_target_with_unheld_direct_grant_on_cold_cache(
    tmp_path, monkeypatch
):
    """A delegate with users.manage can disable a peer but not a target with an unheld grant."""
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'delegated_grants.db'}"
    app, ctx = await _build_users_app(monkeypatch, allow_signup=False, database_url=db_url)
    try:
        delegate = await _seed_user(app, "delegate@example.com")
        ordinary = await _seed_user(app, "ordinary@example.com")
        privileged = await _seed_user(app, "privileged-target@example.com")
        await _grant_direct_permission(app, delegate, "users.manage")
        await _grant_direct_permission(app, privileged, "billing.manage")
        clear_grants_cache()

        login = await _login(app, "127.0.0.1", "delegate@example.com", "SecurePass1!")
        assert login.status_code == 204

        async with _client(app, "127.0.0.1") as client:
            client.cookies.update(login.cookies)
            # Route guard allows the delegate to manage an ordinary target.
            allowed = await client.patch(f"/api/users/admin/{ordinary.id}/disable")
            assert allowed.status_code == 200

            # Target with an unheld direct grant is rejected by the delegation guard.
            clear_grants_cache()
            denied = await client.patch(f"/api/users/admin/{privileged.id}/disable")
            assert denied.status_code == 403
            assert "more privileged" in denied.text

        async with app.state.sm.db.session_factory() as check:
            reloaded = (
                await check.execute(select(User).where(User.id == privileged.id))
            ).scalar_one()
            assert reloaded.is_active is True
    finally:
        await ctx.__aexit__(None, None, None)
        await app.state.sm.db.engine.dispose()


async def test_delegated_admin_fails_closed_when_target_grant_source_raises(tmp_path, monkeypatch):
    """If resolving a target's grants fails, the mutation is denied rather than omitting grants."""
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'delegated_fail_closed.db'}"
    app, ctx = await _build_users_app(monkeypatch, allow_signup=False, database_url=db_url)
    try:
        delegate = await _seed_user(app, "delegate@example.com")
        target = await _seed_user(app, "target@example.com")
        await _grant_direct_permission(app, delegate, "users.manage")
        clear_grants_cache()

        login = await _login(app, "127.0.0.1", "delegate@example.com", "SecurePass1!")
        assert login.status_code == 204

        async def _boom(_request, user):
            if str(getattr(user, "id", "")) == str(target.id):
                raise RuntimeError("grant backend unavailable")
            return frozenset()

        app.state.sm.permissions.add_grant_source(_boom)

        async with _client(app, "127.0.0.1") as client:
            client.cookies.update(login.cookies)
            try:
                response = await client.patch(f"/api/users/admin/{target.id}/disable")
                assert response.status_code == 500
            except RuntimeError as exc:
                assert "grant backend unavailable" in str(exc)

        async with app.state.sm.db.session_factory() as check:
            reloaded = (await check.execute(select(User).where(User.id == target.id))).scalar_one()
            assert reloaded.is_active is True
    finally:
        await ctx.__aexit__(None, None, None)
        await app.state.sm.db.engine.dispose()


async def test_revoked_session_cookie_rejected_while_writer_holds_sqlite_lock(
    tmp_path, monkeypatch
):
    """A cold session-version lookup uses AUTOCOMMIT so writer contention cannot fail open."""
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'revoked_lock.db'}"
    app, ctx = await _build_users_app(monkeypatch, allow_signup=False, database_url=db_url)
    try:
        user = await _seed_user(app, "revoked@example.com")
        async with app.state.sm.db.session_factory() as db:
            row = (await db.execute(select(User).where(User.id == user.id))).scalar_one()
            row.session_version = (row.session_version or 0) + 1
            await finalize_session(db)
        clear_session_version_cache()

        # Hold a BEGIN IMMEDIATE writer lock while auth and membership reads run.
        async with app.state.sm.db.session_factory() as writer:
            await writer.execute(select(User.id).where(User.id == user.id))
            provider = UsersAuthProvider()
            stale_session = {SESSION_VERSION_KEY: 0, SESSION_ID_KEY: "sid-1"}
            still_valid = await provider._version_still_current(
                {"app": app}, user.id, stale_session
            )
            assert still_valid is False

            # Valid uncached cookie lookup (_load_user) also succeeds under writer contention.
            loaded = await provider._load_user(
                {"app": app}, user.id, {SESSION_VERSION_KEY: 1, SESSION_ID_KEY: "sid-2"}
            )
            assert loaded is not None
            assert loaded.email == "revoked@example.com"
            assert "user" in loaded.roles

            # Tenant membership, slug, and service-key lookups succeed under writer contention.
            from starlette.requests import Request
            from tenants.resolution.host_resolver import _read_slug
            from tenants.resolution.resolver import _read_memberships
            from tenants.resolution.token_tenant import _service_tenant

            memberships = await _read_memberships(app, str(user.id))
            assert isinstance(memberships, list)
            assert await _read_slug(app, "nonexistent-slug") is None
            req = Request({"type": "http", "app": app, "headers": []})
            assert await _service_tenant(req, "nonexistent-tenant") is None
            await writer.rollback()
    finally:
        clear_session_version_cache()
        await ctx.__aexit__(None, None, None)
        await app.state.sm.db.engine.dispose()
