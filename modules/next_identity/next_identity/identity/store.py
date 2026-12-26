"""The SDK's session store, kept in the app's database.

Sessions live here rather than in the browser so that the auth server can end
them (back-channel logout) and every worker sees a refreshed token.
"""

from __future__ import annotations

import hashlib
import logging
import time
from typing import Any

from simple_module_db import independent_session
from simple_module_db.engine.independent import committed_read_session
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlmodel import col

from next_identity.models import NextIdentitySession

logger = logging.getLogger(__name__)
_PURGE_INTERVAL_SECONDS = 600


def _stored_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


class DatabaseSessionStore:
    """Implements ``nextidp.aio.SessionStore``."""

    def __init__(self, app: Any) -> None:
        self._app = app
        self._purged_at: float | None = None

    async def get(self, key: str) -> str | None:
        async with committed_read_session(self._app) as db:
            return (
                await db.execute(
                    select(col(NextIdentitySession.value)).where(
                        col(NextIdentitySession.key) == _stored_key(key),
                        col(NextIdentitySession.expires_at) > int(time.time()),
                    )
                )
            ).scalar_one_or_none()

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        values = {"value": value, "expires_at": int(time.time()) + ttl_seconds}
        async with independent_session(self._app) as db:
            dialect = (await db.connection()).dialect.name
            insert = pg_insert if dialect == "postgresql" else sqlite_insert
            await db.execute(
                insert(NextIdentitySession)
                .values(key=_stored_key(key), **values)
                .on_conflict_do_update(index_elements=["key"], set_=values)
            )
        await self._purge_expired()

    async def delete(self, key: str) -> None:
        async with independent_session(self._app) as db:
            await db.execute(
                delete(NextIdentitySession).where(col(NextIdentitySession.key) == _stored_key(key))
            )

    async def _purge_expired(self) -> None:
        """Drop expired entries now and then; ``get`` ignores them either way."""
        now = time.monotonic()
        if self._purged_at is not None and now - self._purged_at < _PURGE_INTERVAL_SECONDS:
            return
        self._purged_at = now
        try:
            async with independent_session(self._app) as db:
                await db.execute(
                    delete(NextIdentitySession).where(
                        col(NextIdentitySession.expires_at) <= int(time.time())
                    )
                )
        except Exception as exc:
            logger.warning("Expired sessions not purged (%s)", type(exc).__name__)
