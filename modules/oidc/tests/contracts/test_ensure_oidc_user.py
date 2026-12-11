"""Tests for oidc.contracts.ensure_oidc_user (#1218) and OidcSettings defaults (#1217)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from oidc.contracts import ensure_oidc_user
from oidc.core.settings import OidcSettings
from oidc.identity.provider import OidcAuthProvider
from oidc.models import OidcUserCache
from simple_module_db.engine.session import init_db
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.requests import Request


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


async def test_ensure_oidc_user_backfills_empty_string_full_name_from_login(
    db_session: AsyncSession,
):
    existing = OidcUserCache(
        issuer="https://idp.example.com",
        subject="sub-empty-name",
        email="",
        full_name="",
    )
    db_session.add(existing)
    await db_session.flush()

    uid = await ensure_oidc_user(
        db_session,
        "https://idp.example.com",
        "sub-empty-name",
        email="bob@example.com",
        full_name="Bob",
    )
    assert uid == existing.id
    await db_session.refresh(existing)
    assert existing.email == "bob@example.com"
    assert existing.full_name == "Bob"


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

    again = await ensure_oidc_user(
        db_session,
        "https://idp.example.com",
        "sub-explicit",
        user_id=explicit_id,
    )
    assert again == explicit_id

    with pytest.raises(ValueError, match="already exists"):
        await ensure_oidc_user(
            db_session,
            "https://idp.example.com",
            "sub-explicit",
            user_id=uuid.uuid4(),
        )

    with pytest.raises(IntegrityError):
        await ensure_oidc_user(
            db_session,
            "https://idp.example.com",
            "sub-different",
            user_id=explicit_id,
        )


async def test_ensure_oidc_user_plain_sqlite_session_rolls_back(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'plain.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(OidcUserCache.__table__.create)
        factory = async_sessionmaker(engine, expire_on_commit=False)

        async with factory() as session:
            await ensure_oidc_user(session, "https://idp.example.com", "sub-rollback")
            await session.rollback()

        async with factory() as session:
            rows = (await session.execute(select(OidcUserCache))).scalars().all()
            assert rows == []
    finally:
        await engine.dispose()


async def test_ensure_oidc_user_concurrent_backfill_preserves_committed_profile(tmp_path):
    # Opt out of BEGIN IMMEDIATE so s1 and s2 can interleave sequentially in
    # one coroutine (simulating concurrent Postgres MVCC snapshots).
    state = init_db(f"sqlite+aiosqlite:///{tmp_path / 'race.db'}", sqlite_begin_immediate=False)
    try:
        async with state.engine.begin() as conn:
            await conn.run_sync(OidcUserCache.__table__.create)

        async with state.session_factory() as s0:
            uid = await ensure_oidc_user(s0, "https://idp.example.com", "sub-race")
            await s0.commit()

        async with state.session_factory() as s1, state.session_factory() as s2:
            # Load the empty row into s2's identity map BEFORE s1 commits its backfill.
            stale = (
                await s2.execute(select(OidcUserCache).where(OidcUserCache.id == uid))
            ).scalar_one()
            assert stale.email == "" and stale.full_name is None

            await ensure_oidc_user(
                s1,
                "https://idp.example.com",
                "sub-race",
                email="first@example.com",
                full_name="First",
            )
            await s1.commit()

            await ensure_oidc_user(
                s2,
                "https://idp.example.com",
                "sub-race",
                email="second@example.com",
                full_name="Second",
            )
            await s2.commit()

        async with state.session_factory() as check:
            row = (
                await check.execute(select(OidcUserCache).where(OidcUserCache.id == uid))
            ).scalar_one()
            assert row.email == "first@example.com"
            assert row.full_name == "First"
    finally:
        await state.engine.dispose()


async def test_ensure_oidc_user_entra_attaches_on_oid_not_sub(tmp_path):
    state = init_db(f"sqlite+aiosqlite:///{tmp_path / 'entra.db'}")
    try:
        async with state.engine.begin() as conn:
            await conn.run_sync(OidcUserCache.__table__.create)
        issuer = "https://login.microsoftonline.com/test-tenant/v2.0"
        claims = {"iss": issuer, "sub": "pairwise-sub", "oid": "entra-oid-42"}
        async with state.session_factory() as db:
            reserved_oid = await ensure_oidc_user(db, issuer, claims["oid"])
            await db.commit()

        app = SimpleNamespace(state=SimpleNamespace(sm=SimpleNamespace(db=state)))
        request = Request({"type": "http", "app": app, "headers": []})
        provider = OidcAuthProvider(
            OidcSettings(provider="entra", tenant_id="test-tenant", client_id="app")
        )
        ctx, _ = await provider.sign_in_from_claims(request, claims)
        assert ctx.id == str(reserved_oid)
    finally:
        await state.engine.dispose()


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
