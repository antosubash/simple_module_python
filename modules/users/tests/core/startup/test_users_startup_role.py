"""Schema-only installs must get a usable signup role at startup (GH #600)."""

from __future__ import annotations

import uuid

import httpx
import pytest
from _users_app_builders import _make_admin_user, _seed_users_settings, _setup_app_db
from simple_module_hosting.boot.app_builder import create_app
from simple_module_hosting.config.settings import Settings
from sqlalchemy import select
from users.core.constants import ADMIN_ROLE_ID, USER_ROLE_ID
from users.models import Role, User, UserRole
from users.module import UsersModule


@pytest.mark.parametrize("renamed_admin", [False, True], ids=["deleted-admin", "renamed-admin"])
@pytest.mark.parametrize("existing_role", [False, True], ids=["schema-only", "custom-role"])
async def test_startup_ensures_signup_role_without_overwriting_existing_role(
    existing_role, renamed_admin
):
    app = create_app(
        Settings(
            database_url="sqlite+aiosqlite:///:memory:",
            environment="testing",
            secret_key="test-secret-key",
            multi_tenant=False,
            redis_url=None,
        )
    )
    await _setup_app_db(app)
    await _seed_users_settings(app, allow_signup=True)
    role_id = uuid.uuid4() if existing_role else USER_ROLE_ID
    description = "Operator's custom role" if existing_role else "Standard user"
    async with app.state.sm.db.session_factory() as db:
        assert (await db.execute(select(Role))).scalars().all() == []
        if existing_role:
            db.add(Role(id=role_id, name="user", description=description))
        if renamed_admin:
            db.add(Role(id=ADMIN_ROLE_ID, name="operators", description="Renamed admin"))
        await db.commit()

    async with app.router.lifespan_context(app):
        # Ordinary startup preserves an operator-deleted or renamed admin role.
        assert {role.name for role in app.state.users.roles_cache} == (
            {"operators", "user"} if renamed_admin else {"user"}
        )
        if renamed_admin:
            async with app.state.sm.db.session_factory.begin() as db:
                await db.delete(await db.get(Role, ADMIN_ROLE_ID))
        assert any(role.id == str(role_id) for role in app.state.users.roles_cache)
        # A scaffolded app completes admin setup before public signup is usable.
        await _make_admin_user(app)
        # Re-running startup must preserve the role and avoid duplicate inserts.
        await UsersModule().on_startup(app)
        assert {role.name for role in app.state.users.roles_cache} == {"admin", "user"}
        assert any(role.id == str(role_id) for role in app.state.users.roles_cache)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            response = await client.post(
                "/api/users/auth/register",
                json={"email": "fresh@example.com", "password": "StrongPass1!"},
            )
        assert response.status_code == 201, response.text
        async with app.state.sm.db.session_factory() as db:
            roles = (await db.execute(select(Role).where(Role.name == "user"))).scalars().all()
            assert len(roles) == 1
            assert (roles[0].id, roles[0].description) == (role_id, description)
            assigned = (
                (
                    await db.execute(
                        select(Role.name)
                        .join(UserRole, UserRole.role_id == Role.id)
                        .join(User, User.id == UserRole.user_id)
                        .where(User.email == "fresh@example.com")
                    )
                )
                .scalars()
                .all()
            )
            assert assigned == ["user"]


async def test_startup_and_bootstrap_role_seeding_suppresses_audit(tmp_path):
    """Boot-seeded system Role rows stay out of the audit log; user/role writes stay audited."""
    from users.core.bootstrap import create_admin, ensure_user_role
    from users.demo import DemoAccount, reconcile_demo_user

    recorded: list[object] = []
    app = create_app(
        Settings(
            database_url=f"sqlite+aiosqlite:///{tmp_path}/startup-role-audit.db",
            environment="testing",
            secret_key="test-secret-key",
            multi_tenant=False,
            redis_url=None,
            modules_enabled=["Auth", "Users"],
        )
    )
    await _setup_app_db(app)
    app.state.sm.db.audit_callback = lambda _session, batch: recorded.extend(batch)

    # Startup seeds the default `user` role silently.
    async with app.router.lifespan_context(app):
        assert [r for r in recorded if r.entity_type == "Role"] == []

        # Re-calling ensure_user_role and creating the first admin suppresses the
        # built-in `admin` Role backfill while still auditing User and UserRole.
        recorded.clear()
        async with app.state.sm.db.session_factory() as db:
            await ensure_user_role(db)
            await create_admin(db, email="first@example.com", password="StrongPass1!")
        types = [r.entity_type for r in recorded]
        assert "Role" not in types
        assert "User" in types
        assert "UserRole" in types

        # Demo reconciliation seeding a missing built-in Role also suppresses Role audit noise.
        recorded.clear()
        async with app.state.sm.db.session_factory() as db:
            await db.delete(await db.get(Role, USER_ROLE_ID))
            await db.commit()
        recorded.clear()
        async with app.state.sm.db.session_factory() as db:
            await reconcile_demo_user(
                db, DemoAccount(role="user", email="demo@example.com", password="", full_name="D")
            )
        demo_types = [r.entity_type for r in recorded]
        assert "Role" not in demo_types
        assert "User" in demo_types
        assert "UserRole" in demo_types

        # Explicit operator Role creation remains audited.
        recorded.clear()
        async with app.state.sm.db.session_factory() as db:
            db.add(Role(name="auditor", description="Audit viewer"))
            await db.commit()
        assert [r.entity_type for r in recorded] == ["Role"]


async def test_ensure_builtin_role_flushes_pending_writes_before_suppressing(tmp_path):
    """Unrelated pending writes stay audited even when ensure_builtin_role seeds a missing role."""
    from users.core.bootstrap import ensure_admin_role

    recorded: list[object] = []
    app = create_app(
        Settings(
            database_url=f"sqlite+aiosqlite:///{tmp_path}/pending-write-role-audit.db",
            environment="testing",
            secret_key="test-secret-key",
            multi_tenant=False,
            redis_url=None,
            modules_enabled=["Auth", "Users"],
        )
    )
    await _setup_app_db(app)
    app.state.sm.db.audit_callback = lambda _session, batch: recorded.extend(batch)

    async with app.state.sm.db.session_factory() as db:
        with db.no_autoflush:
            db.add(Role(name="auditor", description="Explicit operator role"))
            await ensure_admin_role(db)
        await db.commit()

    assert [(r.entity_type, r.action) for r in recorded] == [("Role", "created")]
    assert any(c.get("field") == "name" and c.get("new") == "auditor" for c in recorded[0].changes)


async def test_startup_creates_rows_for_module_mapped_roles(tmp_path):
    """A role a module names in ``map_role`` can be assigned without manual SQL."""
    from users.core.mapped_roles import ensure_mapped_roles

    app = create_app(
        Settings(
            database_url=f"sqlite+aiosqlite:///{tmp_path}/mapped-roles.db",
            environment="testing",
            secret_key="test-secret-key",
            multi_tenant=False,
            redis_url=None,
            modules_enabled=["Auth", "Users"],
        )
    )
    await _setup_app_db(app)
    registry = app.state.sm.permissions
    registry.map_role("agent", ["users.self.profile"])
    registry.map_role("tenant:owner", ["users.self.profile"])
    # The Role model refuses this name; seeding it would stop the boot.
    registry.map_role("Tenant:owner", ["users.self.profile"])
    registry.map_role("revoked", ["users.self.profile"])
    registry.revoke_role("revoked")
    registry.map_role("x" * 64, ["users.self.profile"])
    registry.map_role("y" * 65, ["users.self.profile"])
    async with app.state.sm.db.session_factory.begin() as db:
        db.add(Role(name="editor", description="Operator's own"))
    registry.map_role("editor", ["users.self.profile"])

    async with app.router.lifespan_context(app):
        cached = {role.name for role in app.state.users.roles_cache}
        assert cached == {"agent", "editor", "user", "x" * 64}
        async with app.state.sm.db.session_factory.begin() as db:
            assert await ensure_mapped_roles(db, registry) == []
            editor = (await db.execute(select(Role).where(Role.name == "editor"))).scalar_one()
            assert editor.description == "Operator's own"
