"""Tests for the {{MODULE_NAME}} crud feature (tenant-scoped)."""

# ruff: noqa: I001

from __future__ import annotations

from collections.abc import Iterator

import pytest
from simple_module_db import tenant_context
from sqlalchemy.ext.asyncio import AsyncSession

from {{PACKAGE_NAME}}.contracts.schemas import {{SINGULAR_CLASS}}Create, {{SINGULAR_CLASS}}Update
from {{PACKAGE_NAME}}.web.service import {{SINGULAR_CLASS}}Service

API = "/api/{{MODULE_SLUG}}/"


@pytest.fixture(autouse=True)
def _acting_for_tenant_a() -> Iterator[None]:
    """Every row is one organisation's, so service calls run for a tenant."""
    with tenant_context("tenant-a"):
        yield


class TestService:
    async def test_create(self, db_session: AsyncSession):
        svc = {{SINGULAR_CLASS}}Service(db_session)
        item = await svc.create({{SINGULAR_CLASS}}Create(name="Test"))
        assert item.id is not None
        assert item.is_active is True

    async def test_get_all(self, db_session: AsyncSession):
        svc = {{SINGULAR_CLASS}}Service(db_session)
        await svc.create({{SINGULAR_CLASS}}Create(name="A"))
        await svc.create({{SINGULAR_CLASS}}Create(name="B"))
        assert len(await svc.get_all()) == 2

    async def test_get_by_id(self, db_session: AsyncSession):
        svc = {{SINGULAR_CLASS}}Service(db_session)
        created = await svc.create({{SINGULAR_CLASS}}Create(name="X"))
        found = await svc.get_by_id(created.id)
        assert found is not None
        assert found.name == "X"
        assert await svc.get_by_id(999) is None

    async def test_update(self, db_session: AsyncSession):
        svc = {{SINGULAR_CLASS}}Service(db_session)
        created = await svc.create({{SINGULAR_CLASS}}Create(name="Old"))
        updated = await svc.update(created.id, {{SINGULAR_CLASS}}Update(name="New"))
        assert updated is not None
        assert updated.name == "New"
        assert await svc.update(999, {{SINGULAR_CLASS}}Update(name="Ghost")) is None

    async def test_delete(self, db_session: AsyncSession):
        svc = {{SINGULAR_CLASS}}Service(db_session)
        created = await svc.create({{SINGULAR_CLASS}}Create(name="Doomed"))
        assert await svc.delete(created.id) is True
        assert await svc.delete(999) is False


class TestAPI:
    async def test_list_empty(self, tenant_client):
        async with tenant_client() as (client, _tenant, _user):
            resp = await client.get(API)
        assert resp.status_code == 200
        assert resp.json() == []

    async def test_crud_roundtrip(self, tenant_client):
        async with tenant_client() as (client, _tenant, _user):
            created = await client.post(API, json={"name": "Original"})
            assert created.status_code == 201
            item_id = created.json()["id"]

            got = await client.get(f"{API}{item_id}")
            assert got.json()["name"] == "Original"

            updated = await client.put(f"{API}{item_id}", json={"name": "Updated"})
            assert updated.json()["name"] == "Updated"

            assert (await client.delete(f"{API}{item_id}")).status_code == 204
            assert (await client.get(f"{API}{item_id}")).status_code == 404

    async def test_missing_item_is_404(self, tenant_client):
        async with tenant_client() as (client, _tenant, _user):
            assert (await client.get(f"{API}99999")).status_code == 404
            assert (await client.delete(f"{API}99999")).status_code == 404

    async def test_create_invalid_data(self, tenant_client):
        async with tenant_client() as (client, _tenant, _user):
            resp = await client.post(API, json={"name": ""})
        assert resp.status_code == 422

    async def test_members_can_only_view(self, tenant_client):
        async with (
            tenant_client("owner") as (owner, tenant_id, _),
            tenant_client("member", tenant_id=tenant_id) as (member, _, _),
        ):
            item_id = (await owner.post(API, json={"name": "Shared"})).json()["id"]
            assert (await member.get(f"{API}{item_id}")).status_code == 200
            assert (await member.post(API, json={"name": "No"})).status_code == 403
            assert (await member.delete(f"{API}{item_id}")).status_code == 403
