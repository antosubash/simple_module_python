"""Resumable multipart uploads preserve ``owner_module`` and policy checks (#1285)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from file_storage.contracts import FileStorageService, StoredFile, UploadSessionService
from file_storage.files.service import StoredFileNotFoundError
from simple_module_core.access.file_access import (
    ACTION_PUBLISH,
    FileAccessPolicyRegistry,
    register_file_access_policy,
)
from simple_module_core.access.permission_denied import PermissionDenied
from simple_module_core.access.resources import ResourcePrincipal
from simple_module_db import tenant_context
from simple_module_db.models.listeners import current_user_id
from simple_module_db.queries.resource_policy import OwnedResourcePolicy

API = "/api/file-storage"
TAG = "kuri.maps"


async def _chunks(data: bytes) -> AsyncIterator[bytes]:
    yield data


async def test_multipart_session_persists_owner_module_and_applies_policy(
    app, storage, tenant_client
):
    policy = OwnedResourcePolicy(StoredFile.created_by, bypass_perm="kuri.manage")
    register_file_access_policy(app, TAG, policy, publishable=False)

    async with (
        tenant_client("member") as uploader,
        tenant_client("owner", tenant_id=uploader.tenant_id) as org_admin,
    ):
        payload = b"geojson-data"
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
                        filename="map.geojson",
                        content_type="application/octet-stream",
                        total_size=len(payload),
                        owner_module=TAG,
                    )
                    assert session.owner_module == TAG
                    part = await sessions.write_part(session, 1, _chunks(payload))
                    stored, created = await sessions.complete(session, {1: part.etag})
                    assert created is True
                    await db.commit()
            finally:
                current_user_id.reset(token)

            async with app.state.sm.db.session_factory() as db:
                row = await db.get(StoredFile, stored.id)
                assert row is not None
                assert row.owner_module == TAG
                assert row.public is False

        # Policy controls visibility: uploader sees it, org admin without bypass_perm does not.
        assert (await uploader.client.get(f"{API}/files/{stored.id}")).status_code == 200
        assert (await org_admin.client.get(f"{API}/files/{stored.id}")).status_code == 404
        assert (await org_admin.client.get(f"{API}/files")).json()["total"] == 0
        # Non-publishable policy rejects publishing.
        assert (
            await uploader.client.patch(f"{API}/files/{stored.id}", json={"public": True})
        ).status_code == 403


async def test_multipart_session_validates_owner_module_and_publishable(
    app, storage, tenant_client
):
    async with tenant_client("member") as uploader:
        with tenant_context(uploader.tenant_id):
            token = current_user_id.set(uploader.user_id)
            try:
                async with app.state.sm.db.session_factory() as db:
                    registry = FileAccessPolicyRegistry()
                    files = FileStorageService(
                        db, storage.backend, app.state.file_storage.settings, policies=registry
                    )
                    sessions = UploadSessionService(files)

                    with pytest.raises(ValueError, match="owner tag"):
                        await sessions.create(
                            filename="a.bin",
                            content_type="application/octet-stream",
                            total_size=4,
                            owner_module="BAD TAG",
                        )

                    with pytest.raises(PermissionDenied):
                        await sessions.create(
                            filename="a.bin",
                            content_type="application/octet-stream",
                            total_size=4,
                            public=True,
                            owner_module=TAG,
                        )
            finally:
                current_user_id.reset(token)


async def test_multipart_session_public_owner_module_checks_publish_action(
    app, storage, tenant_client
):
    class PublishTogglePolicy:
        def __init__(self, allow_publish: bool) -> None:
            self.allow_publish = allow_publish

        def filter(self, principal, action, stmt):
            if action == ACTION_PUBLISH and not self.allow_publish:
                return stmt.where(False)
            return stmt

        def can(self, principal, action, obj) -> bool:
            return False

    async with tenant_client("member") as uploader:
        payload = b"public-map"
        principal = ResourcePrincipal(
            user_id=uploader.user_id, tenant_id=uploader.tenant_id, permissions=frozenset()
        )
        with tenant_context(uploader.tenant_id):
            token = current_user_id.set(uploader.user_id)
            try:
                # Publishable + allowed succeeds.
                registry_ok = FileAccessPolicyRegistry()
                registry_ok.register(TAG, PublishTogglePolicy(True), publishable=True)
                async with app.state.sm.db.session_factory() as db:
                    files = FileStorageService(
                        db,
                        storage.backend,
                        app.state.file_storage.settings,
                        policies=registry_ok,
                        principal=principal,
                    )
                    sessions = UploadSessionService(files)
                    session = await sessions.create(
                        filename="ok.bin",
                        content_type="application/octet-stream",
                        total_size=len(payload),
                        public=True,
                        owner_module=TAG,
                    )
                    part = await sessions.write_part(session, 1, _chunks(payload))
                    stored, created = await sessions.complete(session, {1: part.etag})
                    assert created is True and stored.public is True
                    await db.commit()

                # Publishable registry but principal lacks ACTION_PUBLISH fails closed
                # without consuming backend parts, so a later authorized retry succeeds.
                registry_deny = FileAccessPolicyRegistry()
                registry_deny.register(TAG, PublishTogglePolicy(False), publishable=True)
                async with app.state.sm.db.session_factory() as db:
                    files = FileStorageService(
                        db,
                        storage.backend,
                        app.state.file_storage.settings,
                        policies=registry_deny,
                        principal=principal,
                    )
                    sessions = UploadSessionService(files)
                    session = await sessions.create(
                        filename="retry.bin",
                        content_type="application/octet-stream",
                        total_size=len(payload),
                        public=True,
                        owner_module=TAG,
                    )
                    part = await sessions.write_part(session, 1, _chunks(payload))
                    session_id = session.id
                    await db.commit()

                async with app.state.sm.db.session_factory() as db:
                    files = FileStorageService(
                        db,
                        storage.backend,
                        app.state.file_storage.settings,
                        policies=registry_deny,
                        principal=principal,
                    )
                    sessions = UploadSessionService(files)
                    loaded = await sessions.get(session_id)
                    with pytest.raises((PermissionDenied, StoredFileNotFoundError)):
                        await sessions.complete(loaded, {1: part.etag})
                    await db.commit()

                # Parts are still intact and no StoredFile was created; authorized retry completes.
                async with app.state.sm.db.session_factory() as db:
                    files = FileStorageService(
                        db,
                        storage.backend,
                        app.state.file_storage.settings,
                        policies=registry_ok,
                        principal=principal,
                    )
                    sessions = UploadSessionService(files)
                    loaded = await sessions.get(session_id)
                    retried, created = await sessions.complete(loaded, {1: part.etag})
                    assert created is True and retried.public is True
                    await db.commit()
            finally:
                current_user_id.reset(token)


async def test_multipart_session_bounds_total_size_and_owner_module_length(
    app, storage, tenant_client
):
    max_tag = "a" * 128
    too_long_tag = "a" * 129
    async with tenant_client("member") as uploader:
        with tenant_context(uploader.tenant_id):
            token = current_user_id.set(uploader.user_id)
            try:
                async with app.state.sm.db.session_factory() as db:
                    files = FileStorageService(
                        db,
                        storage.backend,
                        app.state.file_storage.settings,
                        policies=FileAccessPolicyRegistry(),
                    )
                    sessions = UploadSessionService(files)
                    for bad_size in (-1, 0):
                        with pytest.raises(ValueError, match="positive"):
                            await sessions.create(
                                filename="a.bin",
                                content_type="application/octet-stream",
                                total_size=bad_size,
                            )
                    with pytest.raises(ValueError, match="owner tag"):
                        await sessions.create(
                            filename="a.bin",
                            content_type="application/octet-stream",
                            total_size=1,
                            owner_module=too_long_tag,
                        )
                    session = await sessions.create(
                        filename="ok.bin",
                        content_type="application/octet-stream",
                        total_size=1,
                        owner_module=max_tag,
                    )
                    part = await sessions.write_part(session, 1, _chunks(b"x"))
                    stored, created = await sessions.complete(session, {1: part.etag})
                    assert created is True
                    await db.commit()
                    row = await db.get(StoredFile, stored.id)
                    assert row is not None and row.owner_module == max_tag
            finally:
                current_user_id.reset(token)
