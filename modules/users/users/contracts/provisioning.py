"""Pre-provision an OAuth-linked local user before their first sign-in (#1278)."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlmodel import col

from users.models import OAuthAccount, User

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


async def ensure_oauth_user(
    session: AsyncSession,
    oauth_name: str,
    account_id: str,
    *,
    issuer: str | None = None,
    username: str | None = None,
    full_name: str | None = None,
    email: str | None = None,
    user_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Idempotently ensure a local ``User`` linked to ``(oauth_name, issuer, account_id)``.

    Returns the existing or newly created user's UUID. Flushed inside a
    savepoint, not committed — the caller controls transaction boundaries.
    ``email`` may be ``None`` (no placeholder required); when the user later
    signs in with a verified IdP email, ``record_profile`` backfills it.
    """
    provider = oauth_name.strip().lower()
    sub = account_id.strip()
    if not provider or not sub:
        raise ValueError("oauth_name and account_id must be non-empty")
    norm_issuer = (issuer or "").strip()
    norm_email = email.strip().lower() if isinstance(email, str) and email.strip() else None
    norm_username = (
        username.strip()[:320] if isinstance(username, str) and username.strip() else None
    )
    norm_name = (
        full_name.strip()[:255] if isinstance(full_name, str) and full_name.strip() else None
    )

    existing = await _find_existing_user_id(session, provider, norm_issuer, sub)
    if existing is not None:
        return existing

    try:
        async with session.begin_nested():
            user = User(
                id=user_id or uuid.uuid4(),
                email=norm_email,
                hashed_password=None,
                is_active=True,
                is_external=True,
                is_verified=norm_email is not None,
                full_name=norm_name,
            )
            session.add(user)
            await session.flush()
            link = OAuthAccount(
                user_id=user.id,
                oauth_name=provider,
                issuer=norm_issuer,
                account_id=sub,
                account_email=norm_email,
                access_token="",
                subject=sub,
                username=norm_username,
                display_name=norm_name,
            )
            session.add(link)
            await session.flush()
            return user.id
    except IntegrityError:
        existing = await _find_existing_user_id(session, provider, norm_issuer, sub)
        if existing is not None:
            return existing
        raise


async def _find_existing_user_id(
    session: AsyncSession, provider: str, issuer: str, account_id: str
) -> uuid.UUID | None:
    stmt = select(OAuthAccount.user_id).where(
        col(OAuthAccount.oauth_name) == provider,
        col(OAuthAccount.issuer) == issuer,
        col(OAuthAccount.account_id) == account_id,
    )
    return (await session.execute(stmt)).scalar_one_or_none()
