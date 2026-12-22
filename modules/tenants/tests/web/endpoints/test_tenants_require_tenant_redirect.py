"""The default ``require_tenant()`` sends a signed-in user to the organisation picker."""

from __future__ import annotations

import httpx
import pytest
from fastapi import APIRouter, Depends, HTTPException
from simple_module_core.access.tenant_required import TenantRequired
from simple_module_hosting.pipeline.tenancy import require_tenant

LOCATION = "/tenants/?reason=tenant_required"


def _mount(app, prefix: str, dep) -> None:
    router = APIRouter(dependencies=[Depends(dep)])

    @router.api_route(f"{prefix}", methods=["GET", "HEAD", "POST"])
    async def probe() -> dict:
        return {"ok": True}

    app.include_router(router)
    app.state.public_routes.add_prefix(prefix, methods={"GET", "HEAD", "POST"})


@pytest.fixture
def probes(app):
    _mount(app, "/probe-page", require_tenant())
    _mount(app, "/api/probe-api", require_tenant())
    _mount(app, "/probe-explicit", require_tenant(on_missing=403))
    _mount(app, "/probe-detail", require_tenant(detail="pick_an_org"))
    _mount(app, "/probe-404", require_tenant(on_missing=lambda _r: HTTPException(404)))
    return app


async def test_signed_in_page_get_redirects_to_the_picker(probes, user_client):
    async with user_client("p@x.io") as (client, _):
        resp = await client.get("/probe-page")
    assert (resp.status_code, resp.headers["location"]) == (303, LOCATION)


async def test_signed_in_page_head_redirects(probes, user_client):
    async with user_client("p@x.io") as (client, _):
        resp = await client.head("/probe-page")
    assert (resp.status_code, resp.headers["location"]) == (303, LOCATION)


async def test_inertia_visit_follows_the_redirect_to_the_picker(probes, user_client):
    async with user_client("p@x.io") as (client, _):
        resp = await client.get("/probe-page", headers={"X-Inertia": "true"}, follow_redirects=True)
    assert [h.status_code for h in resp.history] == [303]
    assert resp.status_code == 200
    assert resp.headers.get("x-inertia") == "true"
    assert str(resp.url).endswith(LOCATION)
    assert resp.json()["component"].startswith("Tenants/")


async def test_api_keeps_the_403(probes, user_client):
    async with user_client("p@x.io") as (client, _):
        resp = await client.get("/api/probe-api")
    assert resp.status_code == 403
    assert resp.json() == {"detail": "tenant_required"}


async def test_mutation_keeps_the_403(probes, user_client):
    async with user_client("p@x.io") as (client, _):
        resp = await client.post("/probe-page", headers={"Accept": "application/json"})
    assert resp.status_code == 403
    assert resp.json()["detail"] == "tenant_required"


async def test_anonymous_page_keeps_the_403(probes):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=probes), base_url="http://t"
    ) as client:
        resp = await client.get("/probe-page")
    assert resp.status_code == 403
    assert "location" not in resp.headers


@pytest.mark.parametrize("path", ["/probe-explicit", "/probe-detail", "/probe-404"])
async def test_explicit_arguments_keep_todays_behaviour(probes, user_client, path):
    async with user_client("p@x.io") as (client, _):
        resp = await client.get(path)
    assert resp.status_code == (404 if path.endswith("404") else 403)
    assert "location" not in resp.headers


async def test_without_the_tenants_handler_the_default_is_a_plain_403(probes, user_client):
    probes.exception_handlers.pop(TenantRequired)
    probes.middleware_stack = None  # rebuilt with the handler gone
    async with user_client("p@x.io") as (client, _):
        resp = await client.get("/probe-page")
    assert resp.status_code == 403
    assert "location" not in resp.headers
