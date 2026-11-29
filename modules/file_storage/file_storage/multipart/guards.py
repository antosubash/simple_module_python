"""Cleanup and shared quota guards for uploads."""

from __future__ import annotations

import logging
import zlib
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast

from simple_module_db.engine.admission import serialize_sqlite_writes
from sqlalchemy import delete, func, select, text
from sqlmodel import col

from file_storage.contracts.service import StorageError
from file_storage.core import constants
from file_storage.core.scope import PLATFORM_TENANT_ID, owning_tenant, platform_scope
from file_storage.models import StoredFile, UploadSession
from file_storage.multipart.support import (
    DirectUploadUnsupportedError,
    QuotaExceededError,
    StorageBusyError,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from file_storage.contracts.service import DirectUploadBackend
    from file_storage.core.settings import FileStorageSettings
    from file_storage.files.service import FileStorageService

_logger = logging.getLogger(__name__)

# Namespace for the quota advisory lock (spells "FSTO"); the tenant's crc32 is added.
_QUOTA_LOCK_KEY = 0x4653544F << 32


class StorageQuota:
    """Quota checks shared by plain uploads and resumable reservations."""

    db: AsyncSession
    settings: FileStorageSettings

    async def _lock_quota(self) -> None:
        quota = self.settings.quota_bytes
        if quota is not None:
            await serialize_sqlite_writes(self.db, StoredFile.__table__, on_busy=StorageBusyError())

    async def _serialize_reservations(self, *, platform: bool = False) -> None:
        """Make concurrent quota admissions take turns on Postgres.

        Each upload sums stored + reserved bytes before recording a file or
        reservation. Under READ COMMITTED, concurrent uploads can read the same
        sum and all pass. The transaction-scoped lock lasts until the new row
        becomes visible at commit. SQLite takes its writer lock in `_lock_quota`.
        """
        bind = self.db.get_bind()
        if bind.dialect.name != "postgresql":
            return
        tenant = owning_tenant(self.db, platform=platform)
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": _QUOTA_LOCK_KEY + zlib.crc32(tenant.encode())},
        )

    async def _check_quota(self, size: int, *, reserve: bool, platform: bool = False) -> None:
        """Refuse ``size`` bytes that would push stored (+ reserved) bytes past the quota.

        Read live, not from the browse screen's cached totals: a cache a minute
        stale would let a burst of sessions each see an empty bucket. With
        ``reserve``, sessions still open count at their declared size, so opening
        many small-looking sessions cannot overbook the quota.
        """
        quota = self.settings.quota_bytes
        if quota is None:
            return
        await self._lock_quota()
        if reserve:
            await self._serialize_reservations(platform=platform)
        stored_query = select(func.coalesce(func.sum(StoredFile.size_bytes), 0))
        reserved_query = select(func.coalesce(func.sum(UploadSession.total_size), 0)).where(
            col(UploadSession.status) == constants.UploadStatus.ACTIVE,
            col(UploadSession.expires_at) > datetime.now(UTC),
        )
        if platform:
            stored_query = stored_query.where(StoredFile.tenant_id == PLATFORM_TENANT_ID)
            reserved_query = reserved_query.where(UploadSession.tenant_id == PLATFORM_TENANT_ID)
        async with platform_scope(self.db, platform):
            stored = await self.db.scalar(stored_query)
            reserved = await self.db.scalar(reserved_query) if reserve else 0
        if (stored or 0) + (reserved or 0) + size > quota:
            raise QuotaExceededError(str(quota))


class UploadGuards(StorageQuota):
    """Mixed into :class:`~file_storage.multipart.sessions.UploadSessionService`."""

    files: FileStorageService

    @property
    def backend(self) -> DirectUploadBackend:
        backend = self.files.backend
        if not getattr(backend, "supports_direct_upload", False):
            raise DirectUploadUnsupportedError(backend.backend_id)
        return cast("DirectUploadBackend", backend)

    async def _abort_backend(self, key: str, upload_id: str) -> None:
        try:
            await self.backend.abort_multipart(key, upload_id)
        except StorageError:
            _logger.exception("file_storage.abort_failed key=%s upload=%s", key, upload_id)

    async def _drop_object(self, key: str) -> None:
        try:
            await self.files.backend.delete(key)
        except StorageError:
            _logger.exception("file_storage.cleanup_failed key=%s", key)

    async def _reject(self, session: UploadSession) -> None:
        """Delete the assembled object and close the session."""
        await self._drop_object(session.key)
        session.status = constants.UploadStatus.ABORTED
        await self.db.flush()

    async def purge_finished(self, *, owner: str | None) -> int:
        """Delete ``owner``'s completed/aborted rows past the retention window."""
        if not owner:
            return 0
        cutoff = datetime.now(UTC) - timedelta(days=self.settings.upload_session_retention_days)
        stmt = delete(UploadSession).where(
            UploadSession.created_by == owner,
            col(UploadSession.status) != constants.UploadStatus.ACTIVE,
            col(UploadSession.expires_at) < cutoff,
        )
        if not getattr(self, "_allow_module_owned", True):
            stmt = stmt.where(col(UploadSession.owner_module).is_(None))
        result = await self.db.execute(stmt)
        return result.rowcount or 0
