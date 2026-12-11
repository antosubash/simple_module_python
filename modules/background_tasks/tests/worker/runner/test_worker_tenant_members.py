"""Worker-side tenant membership lookups and eager-mode app customization sync (#1396)."""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock

import pytest
from background_tasks import worker_tenant_member_ids, worker_user_directory
from background_tasks.worker import principals
from fastapi import FastAPI
from simple_module_core.access.principals import PRINCIPALS_KEY, PrincipalRegistry
from simple_module_core.access.user_directory import (
    GET_MANY_CHUNK,
    DirectoryUser,
    NullUserDirectory,
)
from simple_module_db import init_db
from simple_module_db.engine.query_stats import install_query_stats, track_queries
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

pytestmark = pytest.mark.usefixtures("isolate_principals")


async def test_worker_tenant_member_ids_without_app(
    settings, tmp_path, forbid_app_and_secret_key
) -> None:
    from tenants.models import Membership, Tenant

    path = tmp_path / "tenants.db"
    engine = create_engine(f"sqlite:///{path}")
    u1, u2, outsider = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    try:
        Tenant.metadata.create_all(engine)
        with Session(engine) as sync_db:
            sync_db.add_all(
                [
                    Tenant(id="t1", name="Tenant 1", slug="t1"),
                    Tenant(id="t2", name="Tenant 2", slug="t2"),
                ]
            )
            sync_db.flush()
            sync_db.add_all(
                [
                    Membership(user_id=u1, tenant_id="t1", role="member"),
                    Membership(user_id=u2, tenant_id="t1", role="admin"),
                    Membership(user_id=outsider, tenant_id="t2", role="member"),
                ]
            )
            sync_db.commit()
    finally:
        engine.dispose()

    settings.modules_enabled = ["Auth", "Users", "Tenants"]
    principals.configure_principals(settings)

    state = init_db(f"sqlite+aiosqlite:///{path}")
    install_query_stats(state.engine)
    try:
        async with state.session_factory() as db:
            assert await worker_tenant_member_ids(db, "t1") == {u1, u2}
            assert await worker_tenant_member_ids(db, "t1", [u1, outsider]) == {u1}
            with track_queries() as empty_stats:
                assert await worker_tenant_member_ids(db, "t1", []) == set()
            assert empty_stats.count == 0
            assert await worker_tenant_member_ids(db, "t2") == {outsider}
            # Boundary check for chunked IN queries: GET_MANY_CHUNK and GET_MANY_CHUNK + 1.
            filler = [f"non-member-{i}" for i in range(GET_MANY_CHUNK)]
            with track_queries() as one_chunk:
                assert await worker_tenant_member_ids(db, "t1", [*filler[:-1], u1]) == {u1}
            assert one_chunk.count == 1
            with track_queries() as two_chunks:
                assert await worker_tenant_member_ids(db, "t1", [*filler, u2]) == {u2}
            assert two_chunks.count == 2
    finally:
        await state.engine.dispose()

    # Without the tenants module installed, returns None (matching core's tenant_member_ids).
    principals.configure_principals(
        settings.model_copy(update={"modules_enabled": ["Auth", "Users"]})
    )
    assert await worker_tenant_member_ids(None, "t1", [u1]) is None


async def test_eager_registry_shared_by_worker_directory_and_members(
    forbid_app_and_secret_key,
) -> None:
    custom_dir = NullUserDirectory()
    custom_dir.get_many = AsyncMock(return_value={"u1": DirectoryUser("u1", "eager@example.com")})
    custom_members = AsyncMock(return_value={"u1"})
    registry = PrincipalRegistry(directory=custom_dir, tenant_members=custom_members)
    principals.use_principal_registry(registry)

    assert worker_user_directory() is custom_dir
    assert await worker_tenant_member_ids(object(), "t1", ["u1", "u2"]) == {"u1"}
    custom_members.assert_awaited_once()


async def test_create_app_customize_syncs_eager_worker_tenant_members(settings, tmp_path) -> None:
    from simple_module_hosting import create_app

    custom_members = AsyncMock(return_value={"custom-u1"})
    cfg = settings.model_copy(
        update={
            "database_url": f"sqlite+aiosqlite:///{tmp_path / 'eager.db'}",
            "modules_enabled": ["Auth", "Users", "Tenants"],
        }
    )

    def replace_members(app: FastAPI) -> None:
        app.state.tenant_members = custom_members

    app = create_app(settings=cfg, customize=replace_members)
    try:
        bound = app.state.sm.db.session_factory.kw["info"][PRINCIPALS_KEY]
        principals.use_principal_registry(bound)
        assert await worker_tenant_member_ids(object(), "t1", ["custom-u1", "u2"]) == {"custom-u1"}
        custom_members.assert_awaited_once()
    finally:
        await app.state.sm.db.engine.dispose()

    def clear_members(app: FastAPI) -> None:
        app.state.tenant_members = None

    app2 = create_app(settings=cfg, customize=clear_members)
    try:
        bound2 = app2.state.sm.db.session_factory.kw["info"][PRINCIPALS_KEY]
        principals.use_principal_registry(bound2)
        assert await worker_tenant_member_ids(object(), "t1", ["u1"]) is None
    finally:
        await app2.state.sm.db.engine.dispose()


async def test_worker_tenant_member_ids_prefers_session_bound_registry(
    forbid_app_and_secret_key,
) -> None:
    from types import SimpleNamespace

    app1_dir = NullUserDirectory()
    app2_dir = NullUserDirectory()
    app1_members = AsyncMock(return_value={"app1-u1"})
    app2_members = AsyncMock(return_value={"app2-u2"})
    app1_registry = PrincipalRegistry(directory=app1_dir, tenant_members=app1_members)
    app2_registry = PrincipalRegistry(directory=app2_dir, tenant_members=app2_members)
    principals.use_principal_registry(app2_registry)

    app1_session = SimpleNamespace(info={PRINCIPALS_KEY: app1_registry})
    assert worker_user_directory(app1_session) is app1_dir
    assert worker_user_directory() is app2_dir
    assert await worker_tenant_member_ids(app1_session, "t1", ["app1-u1", "app2-u2"]) == {"app1-u1"}
    app1_members.assert_awaited_once()
    app2_members.assert_not_awaited()
