"""Completing an upload returns promptly when the Celery broker is down or stalled (#1288)."""

from __future__ import annotations

import asyncio
import logging
import socket
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

from _file_storage_uploads_support import API, PART, open_session, payload, upload_all
from background_tasks.executions import after_commit as after_commit_mod
from background_tasks.worker.tenant_celery import TenantCelery


def _closed_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def test_complete_upload_returns_promptly_when_broker_unreachable(
    authenticated_client, storage, monkeypatch, caplog
):
    port = _closed_local_port()
    dead_celery = TenantCelery("dead-broker", broker=f"redis://127.0.0.1:{port}/0")
    dead_celery.conf.task_always_eager = False
    monkeypatch.setattr(after_commit_mod, "current_app", dead_celery)

    data = payload(PART)
    session = (await open_session(authenticated_client, total=len(data))).json()
    await upload_all(authenticated_client, session["id"], data)

    caplog.set_level(logging.WARNING, logger="background_tasks.executions.after_commit")
    t0 = time.monotonic()
    resp = await authenticated_client.post(f"{API}/uploads/{session['id']}/complete", json={})
    elapsed = time.monotonic() - t0

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "completed"
    assert resp.json()["file"]["checksum_sha256"] is None
    assert elapsed < 2.0, f"complete hung for {elapsed:.2f}s with unreachable broker"
    assert any("background_tasks.after_commit.publish_failed" in r.message for r in caplog.records)


async def test_complete_upload_does_not_block_event_loop_when_broker_stalls(
    authenticated_client, storage, monkeypatch, caplog
):
    entered = threading.Event()
    release = threading.Event()

    class _StalledCelery:
        def __init__(self) -> None:
            self.conf = SimpleNamespace(
                task_always_eager=False,
                broker_url="redis://127.0.0.1:6379/0",
                broker_transport_options={},
            )

        @contextmanager
        def connection_for_write(self, **kwargs):
            yield object()

        def send_task(self, *args, **kwargs):
            entered.set()
            release.wait(timeout=5.0)

    monkeypatch.setattr(after_commit_mod, "current_app", _StalledCelery())
    monkeypatch.setattr(after_commit_mod, "PUBLISH_TIMEOUT_SECONDS", 0.25)

    data = payload(PART)
    session = (await open_session(authenticated_client, total=len(data))).json()
    await upload_all(authenticated_client, session["id"], data)

    caplog.set_level(logging.WARNING, logger="background_tasks.executions.after_commit")

    async def _probe_event_loop() -> int:
        # Wait until the broker thread is actively blocked, then confirm the loop still serves HTTP.
        deadline = time.monotonic() + 1.5
        while not entered.is_set():
            if time.monotonic() > deadline:
                raise AssertionError("checksum publisher never started")
            await asyncio.sleep(0)
        probe = await authenticated_client.get(f"{API}/files")
        return probe.status_code

    try:
        t0 = time.monotonic()
        complete_resp, probe_status = await asyncio.gather(
            authenticated_client.post(f"{API}/uploads/{session['id']}/complete", json={}),
            _probe_event_loop(),
        )
        elapsed = time.monotonic() - t0
    finally:
        release.set()

    assert probe_status == 200
    assert complete_resp.status_code == 200, complete_resp.text
    assert complete_resp.json()["status"] == "completed"
    assert elapsed < 2.0
    assert any(
        "background_tasks.after_commit.publish_timed_out" in r.message for r in caplog.records
    )
