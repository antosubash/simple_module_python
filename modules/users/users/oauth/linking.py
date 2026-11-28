"""Issuer-scoped OAuth identity lookup and account linking (#1222, #1278)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi_users import exceptions as fu_exceptions
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from sqlmodel import col

from users.accounts.db_adapter import _is_oauth_identity_conflict
from users.models import OAuthAccount, User
from users.oauth.errors import OAuthAccountLinkedElsewhereError

if TYPE_CHECKING:
    from fastapi import Request
    from sqlalchemy.ext.asyncio import AsyncSession

    from users.accounts.manager import UserManager


async def find_oauth_link(
    session: AsyncSession, provider: str, account_id: str, *, issuer: str = ""
) -> tuple[OAuthAccount, User] | None:
    """Find an existing ``(OAuthAccount, User)`` by ``(provider, issuer, account_id)``.

    When ``issuer`` is non-empty and no issuer-scoped row exists yet, falls back
    to an unscoped legacy/pre-created row (``issuer == ""``) for the same
    ``(provider, account_id)``. Adoption is conditional on ``issuer == ""`` at
    write time so two issuers can never race to claim the same link (#1222).
    """
    exact = await _select_link_with_user(session, provider, issuer, account_id)
    if exact is not None or not issuer:
        return exact
    return await _select_link_with_user(session, provider, "", account_id)


async def _select_link_with_user(
    session: AsyncSession, provider: str, issuer: str, account_id: str
) -> tuple[OAuthAccount, User] | None:
    stmt = (
        select(OAuthAccount, User)
        .join(User, col(User.id) == col(OAuthAccount.user_id))
        .where(
            col(OAuthAccount.oauth_name) == provider,
            col(OAuthAccount.issuer) == issuer,
            col(OAuthAccount.account_id) == account_id,
        )
        .options(selectinload(User.roles))  # ty: ignore[invalid-argument-type]
    )
    row = (await session.execute(stmt)).first()
    return (row[0], row[1]) if row is not None else None


async def complete_oauth_link(
    user_manager: UserManager,
    request: Request,
    *,
    provider: str,
    issuer: str,
    account_id: str,
    account_email: str | None,
    token: dict[str, Any],
    existing_link: OAuthAccount | None,
    existing_user: User | None,
    associate_by_email: bool,
    is_verified_by_default: bool,
) -> User:
    """Update an existing link, attach a link to a matched user, or create a new user."""
    session = user_manager.user_db.session
    norm_email = account_email.lower() if account_email else None
    oauth_dict: dict[str, Any] = {
        "oauth_name": provider,
        "issuer": issuer,
        "access_token": token["access_token"],
        "account_id": account_id,
        "account_email": norm_email,
        "expires_at": token.get("expires_at"),
        "refresh_token": token.get("refresh_token"),
    }

    if existing_link is not None and existing_user is not None:
        if issuer and not existing_link.issuer:
            # Atomic adoption inside a savepoint so a concurrent scoped insert
            # maps to OAuthAccountLinkedElsewhereError instead of HTTP 500.
            try:
                async with session.begin_nested():
                    result = await session.execute(
                        update(OAuthAccount)
                        .where(
                            col(OAuthAccount.id) == existing_link.id,
                            col(OAuthAccount.issuer) == "",
                        )
                        .values(issuer=issuer)
                    )
            except IntegrityError as exc:
                if _is_oauth_identity_conflict(exc):
                    raise OAuthAccountLinkedElsewhereError from None
                raise
            if (result.rowcount or 0) == 0:
                current_issuer = await session.scalar(
                    select(OAuthAccount.issuer).where(col(OAuthAccount.id) == existing_link.id)
                )
                if current_issuer != issuer:
                    raise OAuthAccountLinkedElsewhereError
            existing_link.issuer = issuer
        existing_link.access_token = oauth_dict["access_token"]
        existing_link.expires_at = oauth_dict["expires_at"]
        existing_link.refresh_token = oauth_dict["refresh_token"]
        if norm_email is not None:
            existing_link.account_email = norm_email
        await session.flush()
        return existing_user

    if existing_user is not None:
        if not associate_by_email:
            raise fu_exceptions.UserAlreadyExists()
        return await user_manager.user_db.add_oauth_account(existing_user, oauth_dict)

    # Brand-new user: insert User and OAuthAccount together in one savepoint so
    # a lost identity race never leaves an orphan User holding the email.
    password = user_manager.password_helper.generate()
    user = User(
        email=norm_email,
        hashed_password=user_manager.password_helper.hash(password),
        is_verified=is_verified_by_default,
    )
    try:
        async with session.begin_nested():
            session.add(user)
            await session.flush()
            session.add(OAuthAccount(user_id=user.id, **oauth_dict))
            await session.flush()
    except IntegrityError as exc:
        if _is_oauth_identity_conflict(exc):
            raise OAuthAccountLinkedElsewhereError from None
        if norm_email and await user_manager.user_db.get_by_email(norm_email) is not None:
            raise fu_exceptions.UserAlreadyExists() from None
        raise
    await session.refresh(user)
    await user_manager.on_after_register(user, request)
    return user
