"""Direct tests for the ``tenant`` shared Inertia prop provider."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

from simple_module_core.access.tenancy import TenancyMode
from starlette.requests import Request
from tenants.contracts.schemas import MyTenantView
from tenants.core.constants import TenantStatus
from tenants.resolution import resolver
from tenants.web.shared_props import tenant_shared_props

CREATED = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def _view(tenant_id: str, role: str = "member") -> MyTenantView:
    return MyTenantView(
        id=tenant_id,
        slug=tenant_id,
        name=f"Org {tenant_id}",
        status=TenantStatus.ACTIVE,
        created_at=CREATED,
        role=role,
    )


def _request(**state: Any) -> Request:
    # The provider only reads ``request.state`` and the app's tenancy mode; a real
    # ASGI scope isn't needed.
    app = SimpleNamespace(state=SimpleNamespace())
    return cast("Request", SimpleNamespace(state=SimpleNamespace(**state), app=app))


def test_anonymous_request_contributes_nothing():
    assert tenant_shared_props(_request()) == {}
    assert tenant_shared_props(_request(user=None)) == {}


def test_user_with_no_cached_memberships_gets_empty_lists():
    request = _request(user=SimpleNamespace(id="u1"), tenant_id=None)
    assert tenant_shared_props(request) == {
        "tenant": {"active": None, "memberships": [], "suspended": False}
    }


def test_active_tenant_is_the_membership_matching_request_tenant_id():
    resolver._MEMBERSHIPS["u1"] = [_view("acme", "owner"), _view("globex")]
    request = _request(user=SimpleNamespace(id="u1"), tenant_id="globex")

    tenant = tenant_shared_props(request)["tenant"]

    assert tenant["active"]["id"] == "globex"
    assert tenant["active"]["role"] == "member"
    assert [m["id"] for m in tenant["memberships"]] == ["acme", "globex"]


def test_active_is_none_when_the_resolved_tenant_is_not_a_membership():
    resolver._MEMBERSHIPS["u1"] = [_view("acme")]
    request = _request(user=SimpleNamespace(id="u1"), tenant_id="elsewhere")

    tenant = tenant_shared_props(request)["tenant"]

    assert tenant["active"] is None
    assert len(tenant["memberships"]) == 1


def test_memberships_are_json_safe():
    resolver._MEMBERSHIPS["u1"] = [_view("acme", "admin")]
    request = _request(user=SimpleNamespace(id="u1"), tenant_id="acme")

    tenant = tenant_shared_props(request)["tenant"]

    # ``mode="json"`` turns the datetime into a string Inertia can serialise.
    assert tenant["active"]["created_at"] == CREATED.isoformat().replace("+00:00", "Z")
    assert isinstance(tenant["memberships"][0]["created_at"], str)


def test_suspended_flag_follows_request_state():
    resolver._MEMBERSHIPS["u1"] = [_view("acme")]
    request = _request(user=SimpleNamespace(id="u1"), tenant_id="acme", tenant_suspended=True)
    assert tenant_shared_props(request)["tenant"]["suspended"] is True


def test_memberships_are_looked_up_by_the_users_own_id_only():
    resolver._MEMBERSHIPS["someone-else"] = [_view("secret-org")]
    request = _request(user=SimpleNamespace(id="u1"), tenant_id="secret-org")

    tenant = tenant_shared_props(request)["tenant"]

    assert tenant["memberships"] == []
    assert tenant["active"] is None


def test_user_id_is_stringified_for_the_cache_lookup():
    import uuid

    uid = uuid.uuid4()
    resolver._MEMBERSHIPS[str(uid)] = [_view("acme")]
    request = _request(user=SimpleNamespace(id=uid), tenant_id="acme")

    assert tenant_shared_props(request)["tenant"]["active"]["id"] == "acme"


def _multi_tenant_request(
    *, multi_tenant: bool = True, host: str = "example.com", **state: Any
) -> Request:
    request = _request(user=SimpleNamespace(id="u1"), **state)
    mode = TenancyMode.MULTI if multi_tenant else TenancyMode.SINGLE
    request.app.state.sm = SimpleNamespace(tenancy=mode)
    settings = SimpleNamespace(subdomain_base="example.com")
    request.app.state.tenants = SimpleNamespace(settings=settings)
    cast("Any", request).url = SimpleNamespace(hostname=host)
    return request


def test_switcher_data_is_sent_only_while_multi_tenant():
    resolver._MEMBERSHIPS["u1"] = [_view("acme")]
    on = tenant_shared_props(_multi_tenant_request(tenant_id="acme"))
    off = tenant_shared_props(_multi_tenant_request(multi_tenant=False, tenant_id="acme"))
    assert on["orgSwitcher"] == {
        "activeId": "acme",
        "organisations": [{"id": "acme", "name": "Org acme"}],
    }
    assert "orgSwitcher" not in off


def test_switcher_lists_only_the_users_own_active_organisations():
    suspended = _view("frozen").model_copy(update={"status": TenantStatus.SUSPENDED})
    resolver._MEMBERSHIPS["u1"] = [_view("mine"), suspended]
    resolver._MEMBERSHIPS["u2"] = [_view("theirs"), _view("also-theirs")]

    switcher = tenant_shared_props(_multi_tenant_request(tenant_id="theirs"))["orgSwitcher"]

    assert switcher == {"activeId": None, "organisations": [{"id": "mine", "name": "Org mine"}]}


def test_no_switcher_data_while_the_memberships_are_unknown():
    """A cache miss is not "no organisation": nothing is better than "create or join"."""
    assert "orgSwitcher" not in tenant_shared_props(_multi_tenant_request(tenant_id="acme"))


def test_a_subdomain_offers_only_its_own_organisation():
    """The host beats the session there, so a switch would have no effect."""
    resolver._MEMBERSHIPS["u1"] = [_view("acme"), _view("globex")]

    member = _multi_tenant_request(tenant_id="acme", host="acme.example.com")
    assert tenant_shared_props(member)["orgSwitcher"] == {
        "activeId": "acme",
        "organisations": [{"id": "acme", "name": "Org acme"}],
    }
    # Refused there, so no tenant resolves; a menu would not get them in either.
    visitor = _multi_tenant_request(tenant_id=None, host="other.example.com")
    assert "orgSwitcher" not in tenant_shared_props(visitor)


async def test_a_page_with_its_own_tenant_prop_still_gets_the_switcher(tenant_client):
    async with tenant_client() as me:
        page = await me.client.get("/tenants/members", headers={"X-Inertia": "true"})
    props = page.json()["props"]
    assert "memberships" not in props["tenant"]  # the page's own prop replaced the shared one
    assert props["orgSwitcher"]["activeId"] == me.tenant_id
