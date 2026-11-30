"""API validation tests for full_name across users endpoints (#1315, #1335)."""

from __future__ import annotations

import pytest
from _users_admin_support import _login, _make_user


def _has_full_name_error(resp) -> bool:
    detail = resp.json().get("detail", [])
    return isinstance(detail, list) and any(
        isinstance(item, dict) and item.get("loc") == ["body", "full_name"] for item in detail
    )


@pytest.mark.anyio
async def test_patch_me_validates_and_trims_full_name(anon_client, users_db):
    await _make_user(users_db, "me-val@example.com", full_name="Original")
    await _login(anon_client, "me-val@example.com")

    for bad in ("", "   ", "a" * 201, "a" * 256):
        resp = await anon_client.patch("/api/users/me", json={"full_name": bad})
        assert resp.status_code == 422, f"Expected 422 for {bad!r}, got {resp.status_code}"
        assert _has_full_name_error(resp)

    # Omitted leaves full_name unchanged.
    resp = await anon_client.patch("/api/users/me", json={})
    assert resp.status_code == 200
    assert resp.json()["full_name"] == "Original"

    # Explicit null clears full_name.
    resp = await anon_client.patch("/api/users/me", json={"full_name": None})
    assert resp.status_code == 200
    assert resp.json()["full_name"] is None

    # Whitespace is stripped.
    resp = await anon_client.patch("/api/users/me", json={"full_name": "  Trimmed Name  "})
    assert resp.status_code == 200
    assert resp.json()["full_name"] == "Trimmed Name"

    # Exactly 200 characters is accepted.
    max_name = "x" * 200
    resp = await anon_client.patch("/api/users/me", json={"full_name": max_name})
    assert resp.status_code == 200
    assert resp.json()["full_name"] == max_name


@pytest.mark.anyio
async def test_admin_update_and_create_validate_full_name(admin_client, users_db):
    target = await _make_user(users_db, "adm-target@example.com", full_name="Initial")

    for bad in ("", "   ", "a" * 201, "a" * 256):
        resp = await admin_client.patch(f"/api/users/admin/{target.id}", json={"full_name": bad})
        assert resp.status_code == 422, f"Expected 422 for {bad!r}, got {resp.status_code}"
        assert _has_full_name_error(resp)

        create_resp = await admin_client.post(
            "/api/users/admin",
            json={"email": "new-bad@example.com", "password": "SecurePass1!", "full_name": bad},
        )
        assert create_resp.status_code == 422
        assert _has_full_name_error(create_resp)

        invite_resp = await admin_client.post(
            "/api/users/admin/invite",
            json={"email": "inv-bad@example.com", "full_name": bad},
        )
        assert invite_resp.status_code == 422
        assert _has_full_name_error(invite_resp)

    # Omitted leaves existing full_name unchanged on update.
    resp = await admin_client.patch(f"/api/users/admin/{target.id}", json={})
    assert resp.status_code == 200
    assert resp.json()["full_name"] == "Initial"

    # Explicit null clears full_name on update.
    resp = await admin_client.patch(f"/api/users/admin/{target.id}", json={"full_name": None})
    assert resp.status_code == 200
    assert resp.json()["full_name"] is None

    # Trimmed + 200-char accepted on update.
    resp = await admin_client.patch(
        f"/api/users/admin/{target.id}", json={"full_name": "  Updated Admin  "}
    )
    assert resp.status_code == 200
    assert resp.json()["full_name"] == "Updated Admin"

    max_name = "y" * 200
    resp = await admin_client.patch(f"/api/users/admin/{target.id}", json={"full_name": max_name})
    assert resp.status_code == 200
    assert resp.json()["full_name"] == max_name

    # Invite trims padded full_name.
    invite_ok = await admin_client.post(
        "/api/users/admin/invite",
        json={"email": "inv-trim@example.com", "full_name": "  Invited Person  "},
    )
    assert invite_ok.status_code == 201
    assert invite_ok.json()["full_name"] == "Invited Person"


@pytest.mark.anyio
async def test_register_validates_and_trims_full_name(anon_client, users_app):
    users_app.state.users.settings.allow_signup = True

    for bad in ("", "   ", "a" * 201):
        resp = await anon_client.post(
            "/api/users/auth/register",
            json={"email": "reg-bad@example.com", "password": "SecurePass1!", "full_name": bad},
        )
        assert resp.status_code == 422
        assert _has_full_name_error(resp)

    omitted = await anon_client.post(
        "/api/users/auth/register",
        json={"email": "reg-omit@example.com", "password": "SecurePass1!"},
    )
    assert omitted.status_code == 201
    assert omitted.json()["full_name"] is None

    trimmed = await anon_client.post(
        "/api/users/auth/register",
        json={
            "email": "reg-trim@example.com",
            "password": "SecurePass1!",
            "full_name": "  Reg User  ",
        },
    )
    assert trimmed.status_code == 201
    assert trimmed.json()["full_name"] == "Reg User"
