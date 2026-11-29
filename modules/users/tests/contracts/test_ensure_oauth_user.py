"""Tests for nullable User.email, ensure_oauth_user, and verified email backfill (#1278)."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlmodel import col
from users.contracts import ensure_oauth_user
from users.models import OAuthAccount, User
from users.oauth.identity import OAuthIdentity
from users.oauth.profile import record_profile


async def test_ensure_oauth_user_allows_multiple_null_email_users_and_is_idempotent(db_session):
    uid1 = await ensure_oauth_user(
        db_session,
        "oidc",
        "legacy-1",
        issuer="https://idp.example",
        username="legacy1",
        full_name="Legacy One",
        email=None,
    )
    uid2 = await ensure_oauth_user(
        db_session,
        "oidc",
        "legacy-2",
        issuer="https://idp.example",
        username="legacy2",
        full_name="Legacy Two",
        email=None,
    )
    await db_session.commit()

    assert uid1 != uid2
    u1 = await db_session.get(User, uid1)
    u2 = await db_session.get(User, uid2)
    assert u1 is not None and u1.email is None and u1.is_external is True
    assert u2 is not None and u2.email is None and u2.is_external is True

    # Idempotent: second call returns the same UUID without creating a duplicate.
    again = await ensure_oauth_user(
        db_session,
        "oidc",
        "legacy-1",
        issuer="https://idp.example",
    )
    assert again == uid1

    # Explicit user_id is honored when creating a new user.
    pinned = uuid.uuid4()
    created = await ensure_oauth_user(
        db_session, "oidc", "legacy-3", issuer="https://idp.example", user_id=pinned
    )
    await db_session.commit()
    assert created == pinned


async def test_record_profile_backfills_null_email_from_verified_idp_claim(db_session):
    uid = await ensure_oauth_user(
        db_session,
        "oidc",
        "sub-backfill",
        issuer="https://idp.example",
        full_name="Pre Created",
        email=None,
    )
    await db_session.commit()
    user = await db_session.get(User, uid)
    assert user is not None and user.email is None

    # Unverified IdP email must NOT backfill User.email.
    await record_profile(
        db_session,
        user,
        "oidc",
        OAuthIdentity(
            account_id="sub-backfill",
            email="unverified@example.com",
            email_verified=False,
            subject="sub-backfill",
            issuer="https://idp.example",
        ),
        created=False,
        sync_name=False,
    )
    assert user.email is None

    # Verified IdP email DOES backfill User.email and sets is_verified=True.
    await record_profile(
        db_session,
        user,
        "oidc",
        OAuthIdentity(
            account_id="sub-backfill",
            email="Verified@Example.com",
            email_verified=True,
            subject="sub-backfill",
            issuer="https://idp.example",
            display_name="Real Name",
        ),
        created=False,
        sync_name=False,
    )
    assert user.email == "verified@example.com"
    assert user.is_verified is True

    # Subsequent sign-ins with another verified email NEVER overwrite a non-null email.
    await record_profile(
        db_session,
        user,
        "oidc",
        OAuthIdentity(
            account_id="sub-backfill",
            email="other@example.com",
            email_verified=True,
            subject="sub-backfill",
            issuer="https://idp.example",
        ),
        created=False,
        sync_name=False,
    )
    assert user.email == "verified@example.com"

    link = (
        await db_session.execute(select(OAuthAccount).where(col(OAuthAccount.user_id) == uid))
    ).scalar_one()
    assert link.issuer == "https://idp.example"


async def test_ensure_oauth_user_validates_inputs_and_handles_backfill_conflict(db_session):
    import pytest

    with pytest.raises(ValueError, match="invalid email"):
        await ensure_oauth_user(db_session, "oidc", "bad-email-sub", email="not-an-email")

    with pytest.raises(ValueError, match="oauth_name"):
        await ensure_oauth_user(db_session, "", "sub-1")

    uid = await ensure_oauth_user(db_session, "oidc", "unscoped-sub", email=None)
    await db_session.commit()
    user = await db_session.get(User, uid)
    assert user is not None

    other = User(email="taken@example.com", is_active=True, is_verified=True)
    db_session.add(other)
    await db_session.commit()

    await record_profile(
        db_session,
        user,
        "oidc",
        OAuthIdentity(
            account_id="unscoped-sub",
            email="taken@example.com",
            email_verified=True,
            subject="unscoped-sub",
            issuer="https://idp.example",
        ),
        created=False,
        sync_name=False,
    )
    await db_session.commit()
    assert user.email is None

    assert await ensure_oauth_user(db_session, "oidc", "unscoped-sub") == uid
