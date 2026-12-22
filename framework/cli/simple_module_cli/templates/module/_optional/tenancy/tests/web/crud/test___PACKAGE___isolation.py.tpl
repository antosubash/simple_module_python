"""One organisation never sees, changes or deletes another's {{PACKAGE_NAME}} rows."""

# ruff: noqa: I001

from __future__ import annotations

from simple_module_db import tenant_context
from sqlalchemy.ext.asyncio import AsyncSession

from {{PACKAGE_NAME}}.contracts.schemas import {{SINGULAR_CLASS}}Create, {{SINGULAR_CLASS}}Update
from {{PACKAGE_NAME}}.web.service import {{SINGULAR_CLASS}}Service

API = "/api/{{MODULE_SLUG}}/"


class TestServiceIsolation:
    async def test_other_tenant_cannot_reach_the_row(self, db_session: AsyncSession):
        svc = {{SINGULAR_CLASS}}Service(db_session)
        with tenant_context("tenant-a"):
            mine = await svc.create({{SINGULAR_CLASS}}Create(name="Mine"))
        with tenant_context("tenant-b"):
            assert await svc.get_all() == []
            assert await svc.get_by_id(mine.id) is None
            assert await svc.update(mine.id, {{SINGULAR_CLASS}}Update(name="Stolen")) is None
            assert await svc.delete(mine.id) is False
        with tenant_context("tenant-a"):
            rows = await svc.get_all()
        assert [row.name for row in rows] == ["Mine"]


class TestAPIIsolation:
    async def test_other_organisation_cannot_list_get_update_or_delete(self, tenant_client):
        async with tenant_client() as a, tenant_client() as b:
            assert a.tenant_id != b.tenant_id
            item_id = (await a.client.post(API, json={"name": "Mine"})).json()["id"]

            assert (await b.client.get(API)).json() == []
            assert (await b.client.get(f"{API}{item_id}")).status_code == 404
            attempt = await b.client.put(f"{API}{item_id}", json={"name": "Stolen"})
            assert attempt.status_code == 404
            assert (await b.client.delete(f"{API}{item_id}")).status_code == 404

            still_mine = await a.client.get(f"{API}{item_id}")
            assert still_mine.json()["name"] == "Mine"
