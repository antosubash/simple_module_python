"""API validation tests for full_name on /api/users/me and /api/users/admin (#1315, #1335)."""

from __future__ import annotations

import uuid

import pytest
from fastapi_users.password import PasswordHelper
from sqlalchemy import select
from users.models import Role, User, UserRole

_pw = PasswordHelper()


async def _create_user(
    session, *, email: str, full_name: str, role_names: list[str] | None = None
) -> User:
    user = User(
        id=uuid.uuid4(),
        email=email,
        hashed_password=_pw.hash("SecurePass1!"),
        is_active=True,
        is_superuser=False,
        is_verified=True,
        full_name=full_name,
    )
    session.add(user)
    await session.flush()
    if role_names:
        roles = (
            (await session.execute(select(Role).where(Role.name.in_(role_names)))).scalars().all()
        )
        for role in roles:
            session.add(UserRole(user_id=user.id, role_id=role.id))
    await session.commit()
    await session.refresh(user)
    return user


async def _login(client, email: str) -> None:
    resp = await client.post(
        "/api/users/auth/login",
        data={"username": email, "password": "SecurePass1!"},
    )
    assert resp.status_code == 204


def _has_full_name_error(resp) -> bool:
    detail = resp.json().get("detail", [])
    return isinstance(detail, list) and any(
        isinstance(item, dict) and item.get("loc") == ["body", "full_name"] for item in detail
    )


@pytest.mark.anyio
async def test_patch_me_validates_and_trims_full_name(anon_client, users_db):
    await _create_user(users_db, email="me-val@example.com", full_name="Original")
    await _login(anon_client, "me-val@example.com")

    for bad in ("", "   ", "a" * 201, "a" * 256):
        resp = await anon_client.patch("/api/users/me", json={"full_name": bad})
        assert resp.status_code == 422, f"Expected 422 for {bad!r}, got {resp.status_code}"
        assert _has_full_name_error(resp)

    # Omitted or null leaves full_name unchanged.
    for payload in ({}, {"full_name": None}):
        resp = await anon_client.patch("/api/users/me", json=payload)
        assert resp.status_code == 200
        assert resp.json()["full_name"] == "Original"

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
    target = await _create_user(users_db, email="adm-target@example.com", full_name="Initial")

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

    # Null / omitted leaves existing full_name unchanged on update.
    for payload in ({}, {"full_name": None}):
        resp = await admin_client.patch(f"/api/users/admin/{target.id}", json=payload)
        assert resp.status_code == 200
        assert resp.json()["full_name"] == "Initial"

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
