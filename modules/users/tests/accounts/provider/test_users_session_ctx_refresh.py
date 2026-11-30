"""Regression tests: cached session user_ctx refreshes after profile/admin updates (#1314)."""

from __future__ import annotations

import pytest
from _users_admin_support import _login, _make_user

_INERTIA_HEADERS = {"X-Inertia": "true"}


@pytest.mark.anyio
async def test_self_update_refreshes_cached_auth_user_name(anon_client, users_db):
    await _make_user(users_db, "alice@example.com", full_name="Old Name")
    await _login(anon_client, "alice@example.com")

    # First Inertia request populates session["user_ctx"] with the initial name.
    first = await anon_client.get("/users/me", headers=_INERTIA_HEADERS)
    assert first.status_code == 200
    assert first.json()["props"]["auth"]["user"]["name"] == "Old Name"

    patch_resp = await anon_client.patch("/api/users/me", json={"full_name": "New Name"})
    assert patch_resp.status_code == 200
    assert patch_resp.json()["full_name"] == "New Name"

    # Next request must re-load from DB and expose the updated name in shared auth props.
    second = await anon_client.get("/users/me", headers=_INERTIA_HEADERS)
    assert second.status_code == 200
    assert second.json()["props"]["auth"]["user"]["name"] == "New Name"


@pytest.mark.anyio
async def test_admin_self_update_refreshes_cached_auth_user(anon_client, users_db):
    admin = await _make_user(
        users_db, "admin-self@example.com", full_name="Admin Before", role_names=["admin"]
    )
    await _login(anon_client, "admin-self@example.com")

    first = await anon_client.get("/users/me", headers=_INERTIA_HEADERS)
    assert first.status_code == 200
    assert first.json()["props"]["auth"]["user"]["name"] == "Admin Before"
    assert first.json()["props"]["auth"]["user"]["email"] == "admin-self@example.com"

    patch_resp = await anon_client.patch(
        f"/api/users/admin/{admin.id}",
        json={"email": "admin-after@example.com", "full_name": "Admin After"},
    )
    assert patch_resp.status_code == 200

    second = await anon_client.get("/users/me", headers=_INERTIA_HEADERS)
    assert second.status_code == 200
    auth_user = second.json()["props"]["auth"]["user"]
    assert auth_user["name"] == "Admin After"
    assert auth_user["email"] == "admin-after@example.com"
