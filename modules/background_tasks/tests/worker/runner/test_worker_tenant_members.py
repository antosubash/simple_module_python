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
from simple_module_hosting.config import _secret_key
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


@pytest.fixture(autouse=True)
def _isolate_principals(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("_host_settings", "_app_registry", "_cached_registry", "_revision"):
        monkeypatch.setattr(principals, name, getattr(principals, name))


@pytest.fixture
def _forbid_app_and_secret_key(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_app(*_args, **_kwargs):
        raise AssertionError("FastAPI must not be instantiated by worker membership helpers")

    def fail_secret(*_args, **_kwargs):
        raise AssertionError("ensure_secret_key must not be called by worker membership helpers")

    monkeypatch.setattr(FastAPI, "__init__", fail_app)
    monkeypatch.setattr(_secret_key, "ensure_secret_key", fail_secret)


async def test_worker_tenant_member_ids_without_app(
    settings, tmp_path, _forbid_app_and_secret_key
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
    try:
        async with state.session_factory() as db:
            assert await worker_tenant_member_ids(db, "t1") == {u1, u2}
            assert await worker_tenant_member_ids(db, "t1", [u1, outsider]) == {u1}
            assert await worker_tenant_member_ids(db, "t1", []) == set()
            assert await worker_tenant_member_ids(db, "t2") == {outsider}
            # Boundary check for chunked IN queries: GET_MANY_CHUNK and GET_MANY_CHUNK + 1.
            filler = [f"non-member-{i}" for i in range(GET_MANY_CHUNK)]
            assert await worker_tenant_member_ids(db, "t1", [*filler[:-1], u1]) == {u1}
            assert await worker_tenant_member_ids(db, "t1", [*filler, u2]) == {u2}
    finally:
        await state.engine.dispose()

    # Without the tenants module installed, returns None (matching core's tenant_member_ids).
    principals.configure_principals(
        settings.model_copy(update={"modules_enabled": ["Auth", "Users"]})
    )
    assert await worker_tenant_member_ids(None, "t1", [u1]) is None


async def test_eager_registry_shared_by_worker_directory_and_members(
    _forbid_app_and_secret_key,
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
