"""Compose module file policies with legacy uploader/manage access (#999)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from simple_module_core.access.file_access import (
    ACTION_PUBLISH,
    FileAccessPolicyRegistry,
    validate_owner_module,
)
from simple_module_core.access.permission_denied import PermissionDenied
from simple_module_core.access.resources import ACTION_VIEW, ResourcePrincipal
from simple_module_db.queries.resource_policy import OwnedResourcePolicy, load_authorized
from sqlalchemy import and_, or_, select
from sqlmodel import col

from file_storage.core import constants
from file_storage.models import StoredFile


class FileAccess:
    """A request-bound ResourcePolicy; its SQL filters are authoritative."""

    def __init__(
        self,
        registry: FileAccessPolicyRegistry,
        principal: ResourcePrincipal,
        *,
        public: bool = False,
    ) -> None:
        self.registry = registry
        self.principal = principal
        self.public = public
        self.legacy = OwnedResourcePolicy(
            StoredFile.created_by, bypass_perm=constants.Permission.MANAGE
        )

    def filter(self, principal: ResourcePrincipal, action: str, stmt: Any) -> Any:
        legacy = col(StoredFile.owner_module).is_(None)
        if not self.public:
            owned = self.legacy.predicate(principal, action)
            if owned is not None:
                legacy = and_(legacy, owned)
        clauses = [legacy]
        for tag, entry in self.registry.items():
            if (action == ACTION_PUBLISH or self.public) and not entry.publishable:
                continue
            allowed = entry.policy.filter(principal, action, select(StoredFile.id))
            clauses.append(and_(col(StoredFile.owner_module) == tag, StoredFile.id.in_(allowed)))
        return stmt.where(or_(*clauses))

    def can(self, principal: ResourcePrincipal, action: str, obj: Any) -> bool:
        # Let load_authorized fall back to the action's SQL, including EXISTS policies.
        return False

    def apply(self, stmt: Any, action: str = ACTION_VIEW) -> Any:
        return self.filter(self.principal, action, stmt)

    async def load(self, db: Any, stmt: Any, action: str) -> StoredFile | None:
        row, allowed = await load_authorized(db, self, self.principal, action, stmt)
        if row is not None and not allowed:
            raise PermissionDenied(f"resource:{action}")
        return row


def check_owner_module_upload(
    owner_module: str | None, *, public: bool, policies: FileAccessPolicyRegistry
) -> None:
    """Validate ``owner_module`` and fail closed on unpublishable ``public=True``."""
    if owner_module is None:
        return
    validate_owner_module(owner_module)
    entry = policies.get(owner_module)
    if public and (entry is None or not entry.publishable):
        raise PermissionDenied("resource:publish")


async def authorize_session_publish(files: Any, session: Any) -> tuple[uuid.UUID, datetime] | None:
    """Authorize ``ACTION_PUBLISH`` in a rolled-back savepoint before consuming parts.

    Returns ``(file_id, created_at)`` from the approved probe so completion
    persists the exact identity and timestamp the policy authorized. Translates
    an invisible-row lookup into ``UploadNotFoundError`` so HTTP completion
    returns 404 rather than 500.
    """
    if not (session.public and session.owner_module is not None and files.access is not None):
        return None
    from file_storage.files.service import StoredFileNotFoundError
    from file_storage.multipart.support import UploadNotFoundError

    file_id = uuid.uuid4()
    async with files.db.begin_nested() as sp:
        probe = StoredFile(
            id=file_id,
            tenant_id=session.tenant_id,
            key=session.key,
            filename=session.filename,
            content_type=session.content_type,
            size_bytes=session.total_size,
            backend=files.backend.backend_id,
            checksum_sha256=None,
            public=True,
            owner_module=session.owner_module,
        )
        files.db.add(probe)
        await files.db.flush()
        approved_at = probe.created_at
        try:
            await files.get(probe.id, action=ACTION_PUBLISH)
        except StoredFileNotFoundError as exc:
            raise UploadNotFoundError(str(session.id)) from exc
        finally:
            await sp.rollback()
    return file_id, approved_at
