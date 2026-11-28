"""Write the IdP's profile onto the OAuth link after a sign-in (#877)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import col

from users.models import OAuthAccount, User

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from users.oauth.identity import OAuthIdentity

_LINK_TEXT_MAX = 320
_FULL_NAME_MAX = 255


async def record_profile(
    session: AsyncSession,
    user: User,
    provider: str,
    identity: OAuthIdentity,
    *,
    created: bool,
    sync_name: bool,
) -> None:
    """Refresh the link's profile and ``last_sign_in_at``; set ``full_name`` or empty ``email``.

    ``full_name`` comes from the IdP's display name when this sign-in created
    the account, and on later sign-ins only with ``sync_name``. An existing
    non-null account email is never overwritten, but a pre-created user with
    ``email is None`` backfills from a verified IdP email claim (#1278).
    Flushed, not committed: the request session commits after the response.
    """
    issuer = identity.issuer or ""
    stmt = select(OAuthAccount).where(
        col(OAuthAccount.user_id) == user.id,
        col(OAuthAccount.oauth_name) == provider,
        col(OAuthAccount.issuer) == issuer,
        col(OAuthAccount.account_id) == identity.account_id,
    )
    link = (await session.execute(stmt)).scalar_one_or_none()
    if link is None and issuer:
        fallback = select(OAuthAccount).where(
            col(OAuthAccount.user_id) == user.id,
            col(OAuthAccount.oauth_name) == provider,
            col(OAuthAccount.issuer) == "",
            col(OAuthAccount.account_id) == identity.account_id,
        )
        link = (await session.execute(fallback)).scalar_one_or_none()
    if link is not None:
        if issuer and not link.issuer:
            link.issuer = issuer
        if identity.email and not link.account_email:
            link.account_email = _clip(identity.email.lower(), _LINK_TEXT_MAX)
        link.subject = _clip(identity.subject, _LINK_TEXT_MAX)
        link.username = _clip(identity.username, _LINK_TEXT_MAX)
        link.display_name = _clip(identity.display_name, _LINK_TEXT_MAX)
        link.extra = identity.extra or None
        link.last_sign_in_at = datetime.now(UTC)
    if user.email is None and identity.email and identity.email_verified:
        normalized = _clip(identity.email.lower(), _LINK_TEXT_MAX)
        if normalized:
            try:
                async with session.begin_nested():
                    res = await session.execute(
                        update(User)
                        .where(col(User.id) == user.id, col(User.email).is_(None))
                        .values(email=normalized, is_verified=True)
                    )
                    if (res.rowcount or 0) == 1:
                        user.email = normalized
                        user.is_verified = True
            except IntegrityError:
                # Another account already owns this email: keep signing in without overwriting.
                pass
    name = _clip(identity.display_name, _FULL_NAME_MAX)
    if name and (sync_name or (created and not user.full_name)) and user.full_name != name:
        user.full_name = name
    await session.flush()


def _clip(value: str | None, limit: int) -> str | None:
    value = value.strip() if value else None
    return value[:limit] if value else None
