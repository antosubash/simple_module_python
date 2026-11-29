"""ID-sensitive publish policy and HTTP 404 translation on multipart completion (#1285)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from file_storage.contracts import FileStorageService, UploadSessionService
from file_storage.multipart.support import UploadNotFoundError
from simple_module_core.access.file_access import (
    ACTION_PUBLISH,
    FileAccessPolicyRegistry,
    register_file_access_policy,
)
from simple_module_core.access.resources import ResourcePrincipal
from simple_module_db import tenant_context
from simple_module_db.models.listeners import current_user_id

API = "/api/file-storage"


async def _chunks(data: bytes) -> AsyncIterator[bytes]:
    yield data


async def test_multipart_complete_persists_exact_authorized_uuid(app, storage, tenant_client):
    """The UUID approved during publish authorization is the UUID persisted on StoredFile."""
    seen_ids: list[uuid.UUID] = []

    class InspectIdPolicy:
        def filter(self, principal, action, stmt):
            return stmt

        def can(self, principal, action, obj) -> bool:
            return False

    async with tenant_client("member") as uploader:
        payload = b"id-bound"
        principal = ResourcePrincipal(
            user_id=uploader.user_id, tenant_id=uploader.tenant_id, permissions=frozenset()
        )
        registry = FileAccessPolicyRegistry()
        registry.register("kuri.ids", InspectIdPolicy(), publishable=True)
        with tenant_context(uploader.tenant_id):
            token = current_user_id.set(uploader.user_id)
            try:
                async with app.state.sm.db.session_factory() as db:
                    files = FileStorageService(
                        db,
                        storage.backend,
                        app.state.file_storage.settings,
                        policies=registry,
                        principal=principal,
                    )
                    orig_get = files.get

                    async def spy_get(file_id, **kwargs):
                        if kwargs.get("action") == ACTION_PUBLISH:
                            seen_ids.append(file_id)
                        return await orig_get(file_id, **kwargs)

                    files.get = spy_get  # type: ignore[method-assign]
                    sessions = UploadSessionService(files)
                    session = await sessions.create(
                        filename="id.bin",
                        content_type="application/octet-stream",
                        total_size=len(payload),
                        public=True,
                        owner_module="kuri.ids",
                    )
                    part = await sessions.write_part(session, 1, _chunks(payload))
                    stored, created = await sessions.complete(session, {1: part.etag})
                    assert created is True
                    assert seen_ids == [stored.id]
                    await db.commit()
            finally:
                current_user_id.reset(token)


async def test_complete_maps_view_denied_tagged_public_session_to_not_found(
    app, storage, tenant_client
):
    """View denial during tagged public completion raises UploadNotFoundError and keeps parts."""

    class DenyAllPolicy:
        def filter(self, principal, action, stmt):
            return stmt.where(False)

        def can(self, principal, action, obj) -> bool:
            return False

    register_file_access_policy(app, "kuri.hidden", DenyAllPolicy(), publishable=True)
    async with tenant_client("member") as uploader:
        payload = b"hidden-bytes"
        principal = ResourcePrincipal(
            user_id=uploader.user_id, tenant_id=uploader.tenant_id, permissions=frozenset()
        )
        with tenant_context(uploader.tenant_id):
            token = current_user_id.set(uploader.user_id)
            try:
                async with app.state.sm.db.session_factory() as db:
                    files = FileStorageService(
                        db,
                        storage.backend,
                        app.state.file_storage.settings,
                        policies=app.state.file_access_policies,
                    )
                    sessions = UploadSessionService(files)
                    session = await sessions.create(
                        filename="hidden.bin",
                        content_type="application/octet-stream",
                        total_size=len(payload),
                        public=True,
                        owner_module="kuri.hidden",
                    )
                    part = await sessions.write_part(session, 1, _chunks(payload))
                    session_id = session.id
                    await db.commit()

                async with app.state.sm.db.session_factory() as db:
                    files = FileStorageService(
                        db,
                        storage.backend,
                        app.state.file_storage.settings,
                        policies=app.state.file_access_policies,
                        principal=principal,
                    )
                    sessions = UploadSessionService(files)
                    loaded = await sessions.get(session_id)
                    with pytest.raises(UploadNotFoundError):
                        await sessions.complete(loaded, {1: part.etag})
                    # Parts remain available on the backend for the session.
                    assert len(await sessions.parts(loaded)) == 1
            finally:
                current_user_id.reset(token)
