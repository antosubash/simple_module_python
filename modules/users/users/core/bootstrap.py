"""Shared admin-creation logic used by the CLI and env-var auto-bootstrap."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

import sqlalchemy as sa
from fastapi import FastAPI
from fastapi_users.password import PasswordHelper
from simple_module_core.settings.dotenv import parse_dotenv
from simple_module_db import suppress_audit
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from users.core.constants import (
    ADMIN_ROLE_DESCRIPTION,
    ADMIN_ROLE_ID,
    ADMIN_ROLE_NAME,
    BOOTSTRAP_ENV_KEYS,
    BOOTSTRAP_PASSWORD_GENERATED_ENV_KEY,
    USER_ROLE_DESCRIPTION,
    USER_ROLE_ID,
    USER_ROLE_NAME,
)
from users.models import Role, User, UserRole

logger = logging.getLogger("users.bootstrap")

_EVT_CREATED = "users.bootstrap.created"
_EVT_UPDATED = "users.bootstrap.updated"
_EVT_NOOP = "users.bootstrap.noop"
_EVT_USER_NOOP = "users.bootstrap.user_noop"
_EVT_USER_CREATED = "users.bootstrap.user_created"
_EVT_FAILED = "users.bootstrap.failed"


# The setup wizard and env bootstrap must lock the same first-admin election.
_PG_LOCK_KEY = 0x534D_5345_5455_5041  # "SMSETUPA"


async def _lock_admin_creation(session: AsyncSession) -> None:
    """Serialize admin creation across workers for the rest of this transaction.

    * Postgres: a transaction-scoped advisory lock, released at commit or
      rollback. Taken before the re-check, so under READ COMMITTED the re-check
      reads every admin committed by whoever held the lock before us.
    * SQLite: a write statement that matches no rows. It still opens a write
      transaction and takes the database's RESERVED lock, which a second
      writer blocks on (``busy_timeout``) until this one commits; its own
      re-check then runs against the committed admin.
    """
    connection = await session.connection()
    if connection.dialect.name == "postgresql":
        await session.execute(sa.text("SELECT pg_advisory_xact_lock(:key)"), {"key": _PG_LOCK_KEY})
        return
    table = User.__table__
    await session.execute(
        sa.update(table).where(sa.false()).values(is_superuser=table.c.is_superuser)
    )


@dataclass
class CreateAdminResult:
    user: User
    created: bool  # False when admin already existed and we just ensured the role


async def create_admin(
    db: AsyncSession,
    *,
    email: str,
    password: str,
    full_name: str | None = None,
    force: bool = False,
) -> CreateAdminResult:
    """Create or update an admin user. Idempotent by default.

    - If no user with this email exists: create one with is_active=True,
      is_verified=True, is_superuser=True; hash the password; ensure the
      'admin' Role row exists (create from ADMIN_ROLE_ID if missing);
      insert UserRole.
    - If the user exists and force=True: update the password and ensure the
      admin role is attached.
    - If the user exists and force=False: return created=False without
      changing the password.
    """
    existing = (
        await db.execute(select(User).where(func.lower(User.email) == email.lower()))
    ).scalar_one_or_none()

    admin_role = await ensure_admin_role(db)

    hasher = PasswordHelper()
    if existing is None:
        user = User(
            email=email.lower(),
            hashed_password=hasher.hash(password),
            is_active=True,
            is_verified=True,
            is_superuser=True,
            full_name=full_name,
        )
        db.add(user)
        await db.flush()
        db.add(UserRole(user_id=user.id, role_id=admin_role.id))
        await db.commit()
        await db.refresh(user)
        logger.info(_EVT_CREATED, extra={"email": email, "id": str(user.id)})
        return CreateAdminResult(user=user, created=True)

    if force:
        existing.hashed_password = hasher.hash(password)
        existing.is_active = True
        existing.is_verified = True
        existing.is_superuser = True
        if full_name is not None:
            existing.full_name = full_name
        existing_link = (
            await db.execute(
                select(UserRole).where(
                    col(UserRole.user_id) == existing.id,
                    col(UserRole.role_id) == admin_role.id,
                )
            )
        ).scalar_one_or_none()
        if existing_link is None:
            db.add(UserRole(user_id=existing.id, role_id=admin_role.id))
        await db.commit()
        logger.info(_EVT_UPDATED, extra={"email": email, "id": str(existing.id)})
        return CreateAdminResult(user=existing, created=False)

    logger.info(_EVT_NOOP, extra={"email": email, "id": str(existing.id)})
    return CreateAdminResult(user=existing, created=False)


async def ensure_admin_role(db: AsyncSession) -> Role:
    """Return the administrator role, preserving an existing name or seed ID."""
    # Look up by name first (works on both Postgres and SQLite regardless of UUID
    # storage format), then fall back to id-based lookup in case name was changed.
    admin_role = (
        await db.execute(select(Role).where(col(Role.name) == ADMIN_ROLE_NAME))
    ).scalar_one_or_none()
    if admin_role is None:
        admin_role = (
            await db.execute(select(Role).where(col(Role.id) == ADMIN_ROLE_ID))
        ).scalar_one_or_none()
    if admin_role is None:
        # Schema-only installs do not run the host role seed migration.
        await db.flush()
        admin_role = Role(
            id=ADMIN_ROLE_ID, name=ADMIN_ROLE_NAME, description=ADMIN_ROLE_DESCRIPTION
        )
        with suppress_audit(db):
            db.add(admin_role)
            await db.flush()

    return admin_role


async def ensure_user_role(db: AsyncSession) -> Role:
    """The standard ``user`` Role row, created (and flushed) if it is missing.

    Startup ensures it even in scaffolded hosts whose schema baseline omits
    the host's data migration ``b5018b617142``. Bootstrap callers can also use
    this before startup has run.
    """
    user_role = (
        await db.execute(select(Role).where(col(Role.name) == USER_ROLE_NAME))
    ).scalar_one_or_none()
    if user_role is None:
        user_role = (
            await db.execute(select(Role).where(col(Role.id) == USER_ROLE_ID))
        ).scalar_one_or_none()
    if user_role is None:
        await db.flush()
        user_role = Role(id=USER_ROLE_ID, name=USER_ROLE_NAME, description=USER_ROLE_DESCRIPTION)
        with suppress_audit(db):
            db.add(user_role)
            await db.flush()
    return user_role


async def create_standard_user(
    db: AsyncSession,
    *,
    email: str,
    password: str,
    full_name: str | None = None,
) -> CreateAdminResult:
    """Create a non-admin user with the 'user' role. Idempotent (noop if exists).

    Unlike ``create_admin`` this is not meant to be called from the CLI — it's
    used by the env-var bootstrap to seed a second account for dev/testing.
    """
    existing = (
        await db.execute(select(User).where(func.lower(User.email) == email.lower()))
    ).scalar_one_or_none()
    if existing is not None:
        logger.info(_EVT_USER_NOOP, extra={"email": email, "id": str(existing.id)})
        return CreateAdminResult(user=existing, created=False)

    user_role = await ensure_user_role(db)

    user = User(
        email=email.lower(),
        hashed_password=PasswordHelper().hash(password),
        is_active=True,
        is_verified=True,
        is_superuser=False,
        full_name=full_name,
    )
    db.add(user)
    await db.flush()
    db.add(UserRole(user_id=user.id, role_id=user_role.id))
    await db.commit()
    await db.refresh(user)
    logger.info(_EVT_USER_CREATED, extra={"email": email, "id": str(user.id)})
    return CreateAdminResult(user=user, created=True)


async def _user_table_is_empty(db: AsyncSession) -> bool:
    count = (await db.execute(select(func.count()).select_from(User))).scalar_one()
    return count == 0


def _read_dotenv_bootstrap_vars() -> dict[str, str]:
    """Return SM_USERS_BOOTSTRAP_* entries from ``.env`` (ignore everything else).

    ``UsersSettings`` deliberately doesn't use ``env_file`` — runtime fields
    come from the DB, and pulling the whole ``.env`` in would re-expose every
    SMTP/cookie/token secret as an env knob. So we re-read ``.env`` just for
    the four documented seed keys.
    """
    wanted = set(BOOTSTRAP_ENV_KEYS.values())
    return {k: v for k, v in parse_dotenv().items() if k in wanted}


def resolve_bootstrap_credentials() -> dict[str, str]:
    """Resolve the four bootstrap fields with the same precedence everywhere.

    Order: ``os.environ`` (docker/systemd) → ``.env`` file (documented dev path). Used by both the
    boot-time admin seeder and the dev-only login-page quick-fill so the two stay in lockstep.
    """
    dotenv_vars = _read_dotenv_bootstrap_vars()
    return {
        attr: os.environ.get(env_key) or dotenv_vars.get(env_key, "")
        for attr, env_key in BOOTSTRAP_ENV_KEYS.items()
    }


async def bootstrap_admin_from_env(app: FastAPI) -> None:
    """On-startup hook: create admin from env vars iff users table is empty.

    Resolves each of the four bootstrap fields via
    :func:`resolve_bootstrap_credentials`. If the admin email or password is
    still blank, returns silently — same if the users table already has rows
    (so restarts don't try to re-bootstrap).

    Optionally also creates a non-admin user from
    ``SM_USERS_BOOTSTRAP_USER_EMAIL`` + ``SM_USERS_BOOTSTRAP_USER_PASSWORD`` —
    useful in dev for testing non-admin flows alongside the admin account.
    """
    resolved = resolve_bootstrap_credentials()
    email = resolved["bootstrap_email"]
    password = resolved["bootstrap_password"]
    user_email = resolved["bootstrap_user_email"]
    user_password = resolved["bootstrap_user_password"]

    if not email or not password:
        return

    session_factory = app.state.sm.db.session_factory
    async with session_factory() as session:
        await _lock_admin_creation(session)
        if not await _user_table_is_empty(session):
            logger.debug("users.bootstrap.skipped (users table non-empty)")
            return

        try:
            result = await create_admin(session, email=email, password=password)
            if result.created and os.environ.get(BOOTSTRAP_PASSWORD_GENERATED_ENV_KEY) == "1":
                logger.warning(
                    "first-boot admin created; store this password securely: %s / %s",
                    email,
                    password,
                )
            if user_email and user_password:
                await create_standard_user(
                    session,
                    email=user_email,
                    password=user_password,
                )
        except Exception:
            logger.exception(_EVT_FAILED)
            raise
