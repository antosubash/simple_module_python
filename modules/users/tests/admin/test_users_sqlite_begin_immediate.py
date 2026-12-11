"""GH #1407: File-backed SQLite BEGIN IMMEDIATE regressions on admin routes."""

from __future__ import annotations

from _users_app_builders import _build_users_app, _client, _login
from fastapi_users.password import PasswordHelper
from permissions.grants.source import clear_grants_cache
from permissions.models import UserPermission
from simple_module_db.engine.transaction import finalize_session
from sqlalchemy import select
from users.core.roles_cache import forget_roles_cache
from users.models import Role, User, UserRole


async def _seed_user(app, email: str, password: str, role_name: str = "user") -> User:
    async with app.state.sm.db.session_factory() as db:
        role = (await db.execute(select(Role).where(Role.name == role_name))).scalar_one()
        user = User(
            email=email,
            hashed_password=PasswordHelper().hash(password),
            is_active=True,
            is_verified=True,
        )
        db.add(user)
        await db.flush()
        db.add(UserRole(user_id=user.id, role_id=role.id))
        await finalize_session(db)
        return user


async def _grant_direct_permission(app, user: User, key: str) -> None:
    async with app.state.sm.db.session_factory() as db:
        db.add(UserPermission(user_id=user.id, permission_key=key))
        await finalize_session(db)


async def test_edit_page_succeeds_on_file_sqlite_with_cold_roles_cache(tmp_path, monkeypatch):
    """Clearing the roles cache must not deadlock the user edit route on file-backed SQLite."""
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'edit_roles.db'}"
    app, ctx = await _build_users_app(monkeypatch, allow_signup=False, database_url=db_url)
    try:
        await _seed_user(app, "edit-admin@example.com", "SecurePass1!", role_name="admin")
        target = await _seed_user(app, "target@example.com", "SecurePass1!")
        forget_roles_cache(app)

        async with _client(app, "127.0.0.1") as client:
            login = await client.post(
                "/api/users/auth/login",
                data={"username": "edit-admin@example.com", "password": "SecurePass1!"},
            )
            assert login.status_code == 204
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
    """A delegate with users.manage cannot disable a target with an unheld direct grant."""
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'delegated_grants.db'}"
    app, ctx = await _build_users_app(monkeypatch, allow_signup=False, database_url=db_url)
    try:
        delegate = await _seed_user(app, "delegate@example.com", "SecurePass1!")
        target = await _seed_user(app, "privileged-target@example.com", "SecurePass1!")
        await _grant_direct_permission(app, delegate, "users.manage")
        await _grant_direct_permission(app, target, "billing.manage")
        clear_grants_cache()

        login = await _login(app, "127.0.0.1", "delegate@example.com", "SecurePass1!")
        assert login.status_code == 204
        cookies = login.cookies

        async with _client(app, "127.0.0.1") as client:
            client.cookies.update(cookies)
            response = await client.patch(f"/api/users/admin/{target.id}/disable")
            assert response.status_code == 403

        async with app.state.sm.db.session_factory() as check:
            reloaded = (await check.execute(select(User).where(User.id == target.id))).scalar_one()
            assert reloaded.is_active is True
    finally:
        await ctx.__aexit__(None, None, None)
        await app.state.sm.db.engine.dispose()
