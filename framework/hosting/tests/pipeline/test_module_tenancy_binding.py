"""``ModuleTenancy``: which tenant a request is bound to, and what refuses."""

from __future__ import annotations

import asyncio

import pytest
from _module_tenancy_helpers import MOUNTED, created_app, request_for
from fastapi import Depends, FastAPI, HTTPException, Response
from httpx import ASGITransport, AsyncClient
from simple_module_core.access.tenancy import TenancyMode
from simple_module_db import (
    DEFAULT_TENANT_ID,
    PLATFORM_TENANT_ID,
    TenantIsolationError,
    current_tenant_id,
    no_tenant,
    tenant_context,
)
from simple_module_hosting.pipeline.module_tenancy import ModuleTenancy, TenantUnboundError

SINGLE, MULTI = TenancyMode.SINGLE, TenancyMode.MULTI
shop = ModuleTenancy("shop")


@pytest.fixture(autouse=True)
def _unbound():
    with no_tenant():
        yield


def test_single_runs_in_the_default_tenant():
    request = request_for(created_app(SINGLE), user=None)
    assert shop.resolve_admin(request) == DEFAULT_TENANT_ID
    assert shop.resolve_public(request) == DEFAULT_TENANT_ID


def test_multi_never_falls_back_to_the_default():
    app = created_app(MULTI)
    assert shop.resolve_admin(request_for(app, tenant="acme")) == "acme"
    assert shop.resolve_public(request_for(app)) is None
    with pytest.raises(HTTPException) as exc:
        shop.resolve_admin(request_for(app))
    assert (exc.value.status_code, exc.value.detail) == (403, "tenant_required")


@pytest.mark.parametrize("tenant", [None, "acme"])
def test_an_anonymous_admin_request_is_401_even_with_a_tenant(tenant):
    request = request_for(created_app(MULTI), tenant=tenant, user=None)
    with pytest.raises(HTTPException) as exc:
        shop.resolve_admin(request)
    assert exc.value.status_code == 401
    lax = ModuleTenancy("lax", require_user=False)
    if tenant:
        assert lax.resolve_admin(request) == tenant


def test_an_upstream_tenant_wins_over_a_single_mode():
    app = FastAPI()
    assert shop.resolve_public(request_for(app, tenant="acme", **MOUNTED)) == "acme"
    with tenant_context("beta"):
        assert shop.resolve_admin(request_for(app)) == "beta"
    assert shop.resolve_public(request_for(app, **MOUNTED)) is None


@pytest.mark.parametrize("bad", ["a\n", "", "-x", "x" * 51, PLATFORM_TENANT_ID, 7])
def test_an_invalid_upstream_tenant_is_no_tenant(bad):
    assert shop.resolve_public(request_for(created_app(MULTI), tenant=bad)) is None
    with pytest.raises(ValueError, match="not a valid tenant id"), shop.scope(bad):
        pass


def test_scope_refuses_a_second_tenant_and_always_unbinds():
    with pytest.raises(TenantUnboundError, match="shop"):
        shop.bound()
    with shop.scope("acme"), shop.scope("acme"):
        assert shop.bound() == "acme"
        with pytest.raises(TenantIsolationError), shop.scope("beta"):
            pass
        assert shop.bound() == "acme"
    assert current_tenant_id.get() is None


async def test_a_module_builds_its_own_errors():
    class RequiredError(Exception):
        pass

    class MissingError(Exception):
        pass

    own = ModuleTenancy("own", on_required=RequiredError, on_not_found=MissingError)
    with pytest.raises(RequiredError, match="before using own"):
        own.resolve_admin(request_for(created_app(MULTI)))
    with pytest.raises(MissingError):
        await anext(own.bind_public(request_for(created_app(MULTI))))


async def _get(app: FastAPI, path: str, **headers: str):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://t") as client:
        return await client.get(path, headers=headers)


def _served(mode: TenancyMode) -> FastAPI:
    app = created_app(mode)

    @app.get("/public", dependencies=[Depends(shop.bind_public)])
    async def public(response: Response):
        return {"tenant": shop.bound()}

    return app


async def test_bind_public_reaches_the_endpoint_and_is_404_without_a_tenant():
    assert (await _get(_served(SINGLE), "/public")).json() == {"tenant": DEFAULT_TENANT_ID}
    multi = _served(MULTI)
    found = await _get(multi, "/public", **{"X-Tenant-ID": "acme"})
    assert found.json() == {"tenant": "acme"}
    assert (await _get(multi, "/public")).status_code == 404


async def test_from_request_tells_who_chose_the_tenant():
    fallback = request_for(created_app(SINGLE))
    assert shop.from_request(fallback)  # nothing recorded yet: assume the worst
    async for _ in shop.bind_public(fallback):
        assert not shop.from_request(fallback)
    chosen = request_for(created_app(SINGLE), tenant=DEFAULT_TENANT_ID)
    async for _ in shop.bind_public(chosen):
        assert shop.from_request(chosen)


# --- shared caches -------------------------------------------------------------


def test_a_single_tenant_app_varies_on_nothing():
    request = request_for(created_app(SINGLE))
    response = shop.vary_on_tenant(Response(headers={"Vary": "Accept"}), request)
    assert response.headers["vary"] == "Accept"
    assert "cache-control" not in response.headers


def test_a_multi_tenant_app_varies_on_what_picks_the_tenant():
    request = request_for(created_app(MULTI), tenant="acme")
    request.state.tenant_vary = ("Host", "X-Tenant-ID")
    response = shop.vary_on_tenant(Response(headers={"Vary": "cookie"}), request)
    assert response.headers["vary"] == "cookie, X-Tenant-ID, Host"


def test_a_child_app_serving_a_parents_tenant_is_never_shared_cached():
    request = request_for(FastAPI(), tenant="acme", **MOUNTED)
    cached = Response(headers={"Cache-Control": "public, max-age=60, s-maxage=600"})
    response = shop.vary_on_tenant(cached, request)
    assert response.headers["cache-control"] == "private, max-age=60"
    assert response.headers["vary"] == "Cookie"


def test_a_mounted_child_binds_the_parents_tenant_without_a_user_of_its_own():
    # The parent may keep the user where the child cannot see it.
    request = request_for(FastAPI(), user=None, tenant="acme", **MOUNTED)
    assert shop.resolve_admin(request) == "acme"
    with pytest.raises(HTTPException) as exc:
        shop.resolve_admin(request_for(FastAPI(), user=None, **MOUNTED))
    assert exc.value.status_code == 403


async def test_a_fixed_tenant_is_not_chosen_by_the_request():
    pinned = request_for(created_app(SINGLE), tenant=DEFAULT_TENANT_ID)
    pinned.state.tenant_source = "fixed"
    async for _ in shop.bind_public(pinned):
        assert not shop.from_request(pinned)


# --- the dependency resets when the endpoint does not return ---------------------


@pytest.mark.parametrize("bind", [shop.bind_admin, shop.bind_public])
@pytest.mark.parametrize("failure", [RuntimeError("boom"), asyncio.CancelledError()])
async def test_a_bind_dependency_unbinds_when_the_endpoint_raises_or_is_cancelled(bind, failure):
    gen = bind(request_for(created_app(SINGLE)))
    assert await gen.__anext__() == DEFAULT_TENANT_ID
    assert current_tenant_id.get() == DEFAULT_TENANT_ID
    with pytest.raises(type(failure)):
        await gen.athrow(failure)
    assert current_tenant_id.get() is None


async def test_a_bind_dependency_unbinds_when_closed_unfinished():
    gen = shop.bind_admin(request_for(created_app(SINGLE)))
    await gen.__anext__()
    await gen.aclose()
    assert current_tenant_id.get() is None


async def test_an_endpoint_that_raises_leaves_no_tenant_bound_behind():
    app = _served(SINGLE)

    @app.get("/boom", dependencies=[Depends(shop.bind_public)])
    async def boom():
        raise HTTPException(status_code=418)

    assert (await _get(app, "/boom")).status_code == 418
    assert current_tenant_id.get() is None
