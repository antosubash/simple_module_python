"""Resumable multipart upload sessions (#454).

Splits large uploads into parts (straight to S3, or relayed for filesystem)
using the backend's part listing as truth, while reusing one-shot validation,
tenant-prefixed keys, ownership policy checks, and DB failure compensation.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from simple_module_db.models.listeners import current_user_id
from sqlalchemy import select
from sqlmodel import col

from file_storage.contracts.schemas import StoredFileOut
from file_storage.contracts.service import (
    NotSupportedError,
    Part,
    StorageNotFoundError,
)
from file_storage.core import constants
from file_storage.core.scope import owning_tenant
from file_storage.files import queries
from file_storage.files.access import authorize_session_publish, check_owner_module_upload
from file_storage.files.service import (
    FileStorageService,
    FileTooLargeError,
    StoredFileNotFoundError,
    generate_key,
)
from file_storage.models import StoredFile, UploadSession
from file_storage.multipart.guards import UploadGuards
from file_storage.multipart.support import (
    InvalidPartError,
    PartsMismatchError,
    QuotaExceededError,
    SizeMismatchError,
    UploadClosedError,
    UploadNotFoundError,
    choose_part_size,
    expected_part_size,
    part_path,
    strip_etag,
    total_parts,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class UploadSessionService(UploadGuards):
    """Creates, resumes, completes and aborts a user's upload sessions."""

    def __init__(self, files: FileStorageService, *, allow_module_owned: bool = True) -> None:
        self.files = files
        self.db: AsyncSession = files.db
        self.settings = files.settings
        self._allow_module_owned = allow_module_owned

    # ── Lifecycle ────────────────────────────────────────────────────

    async def create(
        self,
        *,
        filename: str,
        content_type: str,
        total_size: int,
        public: bool = False,
        owner_module: str | None = None,
    ) -> UploadSession:
        if total_size <= 0:
            raise ValueError("total_size must be positive")
        check_owner_module_upload(owner_module, public=public, policies=self.files.policies)
        backend = self.backend
        self.files._check_content_type(content_type)
        if total_size > self.settings.max_direct_upload_bytes:
            raise FileTooLargeError(
                f"Upload exceeds {self.settings.max_direct_upload_bytes} bytes."
            )
        tenant_id = owning_tenant(self.db)
        # Reap abandoned sessions before reserving quota (no worker needed);
        # acquire the quota lock before any backend side effect.
        await self._lock_quota()
        owner = current_user_id.get()
        await self.abort_expired(owner=owner)
        await self.purge_finished(owner=owner)
        await self._check_quota(total_size, reserve=True)
        key = generate_key(tenant_id, filename)
        upload_id = await backend.create_multipart(key, content_type)
        try:
            session = UploadSession(
                tenant_id=tenant_id,
                key=key,
                filename=filename,
                content_type=content_type,
                total_size=total_size,
                part_size=choose_part_size(total_size, self.settings.multipart_part_size_bytes),
                backend_upload_id=upload_id,
                public=public,
                owner_module=owner_module,
                expires_at=datetime.now(UTC)
                + timedelta(seconds=self.settings.upload_session_ttl_seconds),
            )
            self.db.add(session)
            await self.db.flush()
        except Exception:
            await self._abort_backend(key, upload_id)
            raise
        return session

    async def get(self, upload_id: uuid.UUID) -> UploadSession:
        """The caller's own session. Others' ids miss exactly like unknown ones."""
        owner = current_user_id.get()
        stmt = select(UploadSession).where(
            col(UploadSession.id) == upload_id,
            UploadSession.created_by == owner,
        )
        if not self._allow_module_owned:
            stmt = stmt.where(col(UploadSession.owner_module).is_(None))
        session = (await self.db.execute(stmt)).scalar_one_or_none() if owner else None
        if session is None:
            raise UploadNotFoundError(str(upload_id))
        if session.status == constants.UploadStatus.COMPLETED and session.file_id:
            try:
                await self.files.get(session.file_id)
            except StoredFileNotFoundError as exc:
                raise UploadNotFoundError(str(upload_id)) from exc
        return session

    async def get_open(self, upload_id: uuid.UUID) -> UploadSession:
        """:meth:`get`, refusing a finished or expired session."""
        return await self._require_open(await self.get(upload_id))

    async def _require_open(self, session: UploadSession) -> UploadSession:
        if session.status != constants.UploadStatus.ACTIVE:
            raise UploadClosedError(session.status)
        if session.expires_at <= datetime.now(UTC):
            await self.abort(session)
            raise UploadClosedError(constants.UploadStatus.ABORTED)
        return session

    async def _lock(self, session: UploadSession) -> None:
        """Re-read ``session`` under a row lock so concurrent complete/abort serialize."""
        await self.db.refresh(session, with_for_update=True)

    async def parts(self, session: UploadSession) -> list[Part]:
        if session.status != constants.UploadStatus.ACTIVE:
            return []
        try:
            return await self.backend.list_parts(session.key, session.backend_upload_id)
        except StorageNotFoundError:
            return []

    async def abort(self, session: UploadSession) -> None:
        await self._lock(session)
        if session.status == constants.UploadStatus.ACTIVE:
            await self._abort_backend(session.key, session.backend_upload_id)
            session.status = constants.UploadStatus.ABORTED
            await self.db.flush()

    async def abort_expired(self, *, owner: str | None) -> int:
        """Abort ``owner``'s sessions past their deadline; how many went."""
        if not owner:
            return 0
        stmt = select(UploadSession).where(
            UploadSession.created_by == owner,
            col(UploadSession.status) == constants.UploadStatus.ACTIVE,
            col(UploadSession.expires_at) <= datetime.now(UTC),
        )
        if not self._allow_module_owned:
            stmt = stmt.where(col(UploadSession.owner_module).is_(None))
        expired = list((await self.db.execute(stmt)).scalars())
        for session in expired:
            await self.abort(session)
        return len(expired)

    def _check_part_no(self, session: UploadSession, part_no: int) -> None:
        if not 1 <= part_no <= total_parts(session):
            raise InvalidPartError(f"part {part_no} outside 1..{total_parts(session)}")

    async def part_urls(
        self, session: UploadSession, numbers: list[int]
    ) -> tuple[dict[int, str], bool]:
        """``({part: url}, direct)``; ``direct`` is false when parts go through the app."""
        for number in numbers:
            self._check_part_no(session, number)
        ttl = self.settings.s3_presign_ttl_seconds
        try:
            return {
                n: await self.backend.presign_part(
                    session.key, session.backend_upload_id, n, ttl, expected_part_size(session, n)
                )
                for n in numbers
            }, True
        except NotSupportedError:
            return {n: part_path(session.id, n) for n in numbers}, False

    async def write_part(
        self, session: UploadSession, part_no: int, body: AsyncIterator[bytes]
    ) -> Part:
        """Relay one part through the app (backends that cannot presign)."""
        self._check_part_no(session, part_no)
        limit = expected_part_size(session, part_no)
        seen = 0

        async def _bounded() -> AsyncIterator[bytes]:
            nonlocal seen
            async for chunk in body:
                seen += len(chunk)
                if seen > limit:
                    raise InvalidPartError(f"part {part_no} exceeds {limit} bytes")
                yield chunk

        part = await self.backend.write_part(
            session.key, session.backend_upload_id, part_no, _bounded(), max_bytes=limit
        )
        if part.size != limit:
            raise InvalidPartError(f"part {part_no} is {part.size} bytes, expected {limit}")
        return part

    async def complete(
        self, session: UploadSession, claimed: dict[int, str]
    ) -> tuple[StoredFileOut, bool]:
        """Assemble the object and record the file; ``created`` is false on retries."""
        # Lock before assembly so a busy SQLite lock never orphans an assembled object.
        await self._lock_quota()
        await self._lock(session)
        if session.status == constants.UploadStatus.COMPLETED and session.file_id:
            try:
                existing = await self.files.get(session.file_id)
            except StoredFileNotFoundError as exc:
                raise UploadNotFoundError(str(session.id)) from exc
            return StoredFileOut.model_validate(queries.to_out_dict(existing)), False
        await self._require_open(session)
        check_owner_module_upload(
            session.owner_module, public=session.public, policies=self.files.policies
        )

        backend = self.backend
        held = {p.no: p for p in await self.parts(session)}
        wanted = range(1, total_parts(session) + 1)
        missing = [n for n in wanted if n not in held]
        mismatched = [
            n
            for n, etag in claimed.items()
            if n in held and strip_etag(held[n].etag) != strip_etag(etag)
        ] + [n for n in wanted if n in held and held[n].size != expected_part_size(session, n)]
        if missing or mismatched or set(held) - set(wanted):
            raise PartsMismatchError(missing, sorted(set(mismatched)))

        authorized = await authorize_session_publish(self.files, session)
        await backend.complete_multipart(
            session.key, session.backend_upload_id, [held[n] for n in wanted]
        )
        info = await backend.head(session.key)
        if info.size != session.total_size:
            await self._reject(session)
            raise SizeMismatchError(session.total_size, info.size)
        # The declared size is only a claim; the stored object is the fact. Limits
        # are re-checked against it, in the transaction that records the file.
        max_bytes = self.settings.max_direct_upload_bytes
        if info.size > max_bytes:
            await self._reject(session)
            raise FileTooLargeError(f"Upload exceeds {max_bytes} bytes.")
        try:
            await self._check_quota(info.size, reserve=False)
        except QuotaExceededError:
            await self._reject(session)
            raise

        try:
            row_kwargs: dict = {
                "tenant_id": session.tenant_id,
                "key": session.key,
                "filename": session.filename,
                "content_type": session.content_type,
                "size_bytes": info.size,
                "backend": self.files.backend.backend_id,
                "checksum_sha256": None,
                "public": session.public,
                "owner_module": session.owner_module,
            }
            if authorized is not None:
                row_kwargs["id"], row_kwargs["created_at"] = authorized
            row = StoredFile(**row_kwargs)
            self.db.add(row)
            await self.db.flush()
            await self.db.refresh(row)
            session.status = constants.UploadStatus.COMPLETED
            session.file_id = row.id
            await self.db.flush()
        except Exception:
            await self._drop_object(session.key)
            raise
        return StoredFileOut.model_validate(queries.to_out_dict(row)), True
