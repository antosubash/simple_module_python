"""Public contract for pre-creating OIDC user cache rows (#1218)."""

from __future__ import annotations

import uuid as uuid_mod

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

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

    ``issuer`` must match the token's exact ``iss`` claim and ``subject`` must
    match the configured ``uid_claim`` (``sub`` for ``generic``, ``oid`` for
    ``entra``). Callers must commit ``session`` so subsequent OIDC sign-ins
    attach to the reserved UUID.

    Raises ``ValueError`` if ``issuer`` or ``subject`` is blank, or if a row
    already exists for ``(issuer, subject)`` with a different ``id`` than an
    explicitly requested ``user_id``.
    """
    if not isinstance(issuer, str) or not issuer.strip():
        raise ValueError("issuer must be a non-empty string")
    if not isinstance(subject, str) or not subject.strip():
        raise ValueError("subject must be a non-empty string")

    conn = await session.connection()
    insert_fn = pg_insert if conn.dialect.name == "postgresql" else sqlite_insert
    candidate_id = user_id if user_id is not None else uuid_mod.uuid4()
    insert_stmt = (
        insert_fn(OidcUserCache)
        .values(
            id=candidate_id,
            issuer=issuer,
            subject=subject,
            email=email or "",
            full_name=full_name,
            last_login_at=None,
        )
        .on_conflict_do_nothing(index_elements=["issuer", "subject"])
    )
    result = await session.execute(insert_stmt)
    inserted = (result.rowcount or 0) > 0

    stmt = select(OidcUserCache).where(
        col(OidcUserCache.issuer) == issuer,
        col(OidcUserCache.subject) == subject,
    )
    row = (await session.execute(stmt)).scalar_one()
    row_id = row.id

    if user_id is not None and row_id != user_id:
        raise ValueError(
            f"OIDC user ({issuer!r}, {subject!r}) already exists with id {row_id}, "
            f"cannot assign {user_id}"
        )

    if not inserted:
        updated = False
        if email:
            res = await session.execute(
                update(OidcUserCache)
                .where(
                    col(OidcUserCache.id) == row_id,
                    or_(col(OidcUserCache.email).is_(None), col(OidcUserCache.email) == ""),
                )
                .values(email=email)
                .execution_options(synchronize_session=False)
            )
            updated = updated or (res.rowcount or 0) > 0
        if full_name:
            res = await session.execute(
                update(OidcUserCache)
                .where(
                    col(OidcUserCache.id) == row_id,
                    or_(
                        col(OidcUserCache.full_name).is_(None),
                        col(OidcUserCache.full_name) == "",
                    ),
                )
                .values(full_name=full_name)
                .execution_options(synchronize_session=False)
            )
            updated = updated or (res.rowcount or 0) > 0
        if updated:
            await session.refresh(row)
    return row_id
