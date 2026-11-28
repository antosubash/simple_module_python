"""Tests for oidc.contracts.ensure_oidc_user (#1218) and OidcSettings defaults (#1217)."""

from __future__ import annotations

import uuid

import pytest
from oidc.contracts import ensure_oidc_user
from oidc.core.settings import OidcSettings
from oidc.models import OidcUserCache
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession


def test_role_mapping_defaults_to_empty_dict():
    settings = OidcSettings()
    assert settings.role_mapping == {}


async def test_ensure_oidc_user_is_idempotent_and_backfills_missing_fields(
    db_session: AsyncSession,
):
    first = await ensure_oidc_user(
        db_session,
        "https://idp.example.com",
        "sub-1",
    )
    second = await ensure_oidc_user(
        db_session,
        "https://idp.example.com",
        "sub-1",
        email="alice@example.com",
        full_name="Alice",
    )
    assert first == second

    row = (
        await db_session.execute(select(OidcUserCache).where(OidcUserCache.id == first))
    ).scalar_one()
    assert row.email == "alice@example.com"
    assert row.full_name == "Alice"
    assert row.last_login_at is None

    # Subsequent call with different metadata does not overwrite existing values.
    third = await ensure_oidc_user(
        db_session,
        "https://idp.example.com",
        "sub-1",
        email="other@example.com",
        full_name="Other",
    )
    assert third == first
    assert row.email == "alice@example.com"
    assert row.full_name == "Alice"


async def test_ensure_oidc_user_honors_explicit_user_id_and_rejects_mismatch(
    db_session: AsyncSession,
):
    explicit_id = uuid.uuid4()
    created = await ensure_oidc_user(
        db_session,
        "https://idp.example.com",
        "sub-explicit",
        user_id=explicit_id,
    )
    assert created == explicit_id

    # Same explicit_id is idempotent.
    again = await ensure_oidc_user(
        db_session,
        "https://idp.example.com",
        "sub-explicit",
        user_id=explicit_id,
    )
    assert again == explicit_id

    # Different explicit_id for existing (issuer, subject) raises ValueError.
    with pytest.raises(ValueError, match="already exists"):
        await ensure_oidc_user(
            db_session,
            "https://idp.example.com",
            "sub-explicit",
            user_id=uuid.uuid4(),
        )

    # Reusing the same explicit_id for a different (issuer, subject) raises IntegrityError.
    with pytest.raises(IntegrityError):
        await ensure_oidc_user(
            db_session,
            "https://idp.example.com",
            "sub-different",
            user_id=explicit_id,
        )


@pytest.mark.parametrize(
    ("issuer", "subject"),
    [
        ("", "sub"),
        ("   ", "sub"),
        ("https://idp.example.com", ""),
        ("https://idp.example.com", " "),
    ],
)
async def test_ensure_oidc_user_rejects_blank_identity(
    db_session: AsyncSession, issuer: str, subject: str
):
    with pytest.raises(ValueError):
        await ensure_oidc_user(db_session, issuer, subject)
