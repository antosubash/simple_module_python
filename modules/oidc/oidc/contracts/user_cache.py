"""Public contract for pre-creating OIDC user cache rows (#1218)."""

from __future__ import annotations

import uuid as uuid_mod

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from oidc.models import OidcUserCache


async def ensure_oidc_user(
    session: AsyncSession,
    issuer: str,
    subject: str,
    *,
    email: str | None = None,
    full_name: str | None = None,
    user_id: uuid_mod.UUID | None = None,
) -> uuid_mod.UUID:
    """Idempotently reserve a framework UUID for an ``(issuer, subject)`` pair.

    Used by data importers that need a stable user UUID before the person has
    ever signed in via OIDC. When they later authenticate, the login path
    matches the same ``(issuer, subject)`` row and attaches to this UUID.

    Raises ``ValueError`` if ``issuer`` or ``subject`` is blank, or if a row
    already exists for ``(issuer, subject)`` with a different ``id`` than an
    explicitly requested ``user_id``.
    """
    if not isinstance(issuer, str) or not issuer.strip():
        raise ValueError("issuer must be a non-empty string")
    if not isinstance(subject, str) or not subject.strip():
        raise ValueError("subject must be a non-empty string")

    stmt = select(OidcUserCache).where(
        OidcUserCache.issuer == issuer,
        OidcUserCache.subject == subject,
    )
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None:
        try:
            async with session.begin_nested():
                row = OidcUserCache(
                    id=user_id if user_id is not None else uuid_mod.uuid4(),
                    issuer=issuer,
                    subject=subject,
                    email=email or "",
                    full_name=full_name,
                    last_login_at=None,
                )
                session.add(row)
                await session.flush()
            return row.id
        except IntegrityError:
            row = (await session.execute(stmt)).scalar_one_or_none()
            if row is None:
                raise

    if user_id is not None and row.id != user_id:
        raise ValueError(
            f"OIDC user ({issuer!r}, {subject!r}) already exists with id {row.id}, "
            f"cannot assign {user_id}"
        )

    changed = False
    if email and not row.email:
        row.email = email
        changed = True
    if full_name is not None and row.full_name is None:
        row.full_name = full_name
        changed = True
    if changed:
        await session.flush()
    return row.id
