"""Generic upload routes refuse module-owned sessions (#1289)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from _file_storage_uploads_support import API, PART, open_session, payload, put_part, upload_all
from file_storage.contracts import FileStorageService, StoredFile, UploadSessionService
from file_storage.core import constants
from file_storage.models import UploadSession
from simple_module_core.access.file_access import file_access_policies
from simple_module_db import tenant_context
from simple_module_db.models.listeners import current_user_id
from sqlalchemy import select

pytestmark = pytest.mark.usefixtures("checksum_calls")

TAG = "kuri.maps"


async def _chunks(data: bytes) -> AsyncIterator[bytes]:
    yield data


async def test_generic_upload_routes_refuse_module_owned_session(app, storage, tenant_client):
    async with tenant_client("member") as uploader:
        data = payload(PART)
        with tenant_context(uploader.tenant_id):
            token = current_user_id.set(uploader.user_id)
            try:
                async with app.state.sm.db.session_factory() as db:
                    files = FileStorageService(
                        db,
                        storage.backend,
                        app.state.file_storage.settings,
                        policies=file_access_policies(app),
                    )
                    sessions = UploadSessionService(files)
                    session = await sessions.create(
                        filename="map.geojson",
                        content_type="application/octet-stream",
                        total_size=len(data),
                        owner_module=TAG,
                    )
                    part = await sessions.write_part(session, 1, _chunks(data))
                    sid = session.id
                    await db.commit()
            finally:
                current_user_id.reset(token)

        # Even the session's own uploader cannot touch it through the generic routes.
        for call in (
            uploader.client.get(f"{API}/uploads/{sid}"),
            uploader.client.post(f"{API}/uploads/{sid}/part-urls", json={"parts": [1]}),
            put_part(uploader.client, str(sid), 1, data),
            uploader.client.post(
                f"{API}/uploads/{sid}/complete", json={"parts": [{"n": 1, "etag": part.etag}]}
            ),
            uploader.client.delete(f"{API}/uploads/{sid}"),
        ):
            assert (await call).status_code == 404

        with tenant_context(uploader.tenant_id):
            async with app.state.sm.db.session_factory() as db:
                row = await db.get(UploadSession, sid)
                assert row is not None and row.status == constants.UploadStatus.ACTIVE
                assert (await db.execute(select(StoredFile))).scalars().all() == []

            # The owning module can still complete it directly via UploadSessionService.
            token = current_user_id.set(uploader.user_id)
            try:
                async with app.state.sm.db.session_factory() as db:
                    files = FileStorageService(
                        db,
                        storage.backend,
                        app.state.file_storage.settings,
                        policies=file_access_policies(app),
                    )
                    sessions = UploadSessionService(files)
                    loaded = await sessions.get(sid)
                    stored, created = await sessions.complete(loaded, {1: part.etag})
                    assert created is True
                    await db.commit()
                    file_row = await db.get(StoredFile, stored.id)
                    assert file_row is not None and file_row.owner_module == TAG
            finally:
                current_user_id.reset(token)

        # Still hidden from generic routes after completion.
        assert (await uploader.client.get(f"{API}/uploads/{sid}")).status_code == 404
        assert (
            await uploader.client.post(f"{API}/uploads/{sid}/complete", json={})
        ).status_code == 404


async def test_generic_routes_do_not_abort_expired_module_owned_session(
    app, storage, tenant_client
):
    async with tenant_client("member") as uploader:
        with tenant_context(uploader.tenant_id):
            token = current_user_id.set(uploader.user_id)
            try:
                async with app.state.sm.db.session_factory() as db:
                    files = FileStorageService(
                        db,
                        storage.backend,
                        app.state.file_storage.settings,
                        policies=file_access_policies(app),
                    )
                    sessions = UploadSessionService(files)
                    session = await sessions.create(
                        filename="expired.bin",
                        content_type="application/octet-stream",
                        total_size=PART,
                        owner_module=TAG,
                    )
                    finished = await sessions.create(
                        filename="old-finished.bin",
                        content_type="application/octet-stream",
                        total_size=PART,
                        owner_module=TAG,
                    )
                    await sessions.abort(finished)
                    session.expires_at = datetime.now(UTC) - timedelta(hours=1)
                    finished.expires_at = datetime.now(UTC) - timedelta(days=30)
                    sid = session.id
                    finished_id = finished.id
                    await db.commit()
            finally:
                current_user_id.reset(token)

        assert (
            await uploader.client.post(f"{API}/uploads/{sid}/part-urls", json={"parts": [1]})
        ).status_code == 404
        assert (await put_part(uploader.client, str(sid), 1, b"x" * PART)).status_code == 404

        # Creating a generic session must not abort expired or purge finished module-owned sessions.
        assert (await open_session(uploader.client, total=PART)).status_code == 201

        with tenant_context(uploader.tenant_id):
            token = current_user_id.set(uploader.user_id)
            try:
                async with app.state.sm.db.session_factory() as db:
                    row = await db.get(UploadSession, sid)
                    assert row is not None and row.status == constants.UploadStatus.ACTIVE
                    assert await db.get(UploadSession, finished_id) is not None
                    files = FileStorageService(
                        db,
                        storage.backend,
                        app.state.file_storage.settings,
                        policies=file_access_policies(app),
                    )
                    sessions = UploadSessionService(files)
                    await sessions.abort(await sessions.get(sid))
                    await db.commit()
                    assert (
                        await db.get(UploadSession, sid)
                    ).status == constants.UploadStatus.ABORTED
            finally:
                current_user_id.reset(token)


async def test_generic_upload_routes_still_allow_unowned_sessions(authenticated_client, storage):
    data = payload(PART)
    session = (await open_session(authenticated_client, total=len(data))).json()
    await upload_all(authenticated_client, session["id"], data)
    resp = await authenticated_client.post(f"{API}/uploads/{session['id']}/complete", json={})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "completed"
