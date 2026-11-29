"""Batch put_many and delete_many on S3Backend (#1304)."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Generator
from contextlib import asynccontextmanager

import boto3
import pytest
from file_storage.backends import build_backend
from file_storage.contracts import PutItem, StorageBackendError
from file_storage.core import constants
from file_storage.core.settings import FileStorageSettings
from file_storage.multipart.support import SizeMismatchError
from moto.server import ThreadedMotoServer

_BUCKET = "batch-test-bucket"
_REGION = "us-east-1"


@pytest.fixture(scope="module")
def moto_endpoint() -> Generator[str, None, None]:
    server = ThreadedMotoServer(port=0)
    server.start()
    host, port = server.get_host_and_port()
    yield f"http://{host}:{port}"
    server.stop()


@pytest.fixture
def s3_settings(moto_endpoint: str) -> FileStorageSettings:
    return FileStorageSettings(
        backend=constants.BackendId.S3,
        s3_bucket=_BUCKET,
        s3_region=_REGION,
        s3_access_key_id="test",
        s3_secret_access_key="test",
        s3_endpoint_url=moto_endpoint,
    )


@pytest.fixture(autouse=True)
def reset_bucket(moto_endpoint: str):
    client = boto3.client(
        "s3",
        region_name=_REGION,
        endpoint_url=moto_endpoint,
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )
    with contextlib.suppress(client.exceptions.ClientError):
        paginator = client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=_BUCKET):
            objs = [{"Key": o["Key"]} for o in page.get("Contents", [])]
            if objs:
                client.delete_objects(Bucket=_BUCKET, Delete={"Objects": objs})
        client.delete_bucket(Bucket=_BUCKET)
    client.create_bucket(Bucket=_BUCKET)
    yield


async def _read(backend, key: str) -> bytes:
    return b"".join([chunk async for chunk in await backend.get(key)])


async def test_s3_put_many_and_delete_many_roundtrip_opens_one_client_each(
    s3_settings, monkeypatch
):
    backend = build_backend(s3_settings)
    real_client = backend._client
    opens = 0

    @asynccontextmanager
    async def counted_client():
        nonlocal opens
        opens += 1
        async with real_client() as client:
            yield client

    monkeypatch.setattr(backend, "_client", counted_client)

    items = [
        PutItem(
            key=f"pages/site/rev1/file-{i}.html",
            data=f"<p>{i}</p>".encode(),
            content_type="text/html",
        )
        for i in range(25)
    ]
    await backend.put_many(items, max_concurrency=8)
    assert opens == 1

    # Verify contents outside counted client.
    monkeypatch.setattr(backend, "_client", real_client)
    assert await _read(backend, "pages/site/rev1/file-0.html") == b"<p>0</p>"
    assert await _read(backend, "pages/site/rev1/file-24.html") == b"<p>24</p>"

    opens = 0
    monkeypatch.setattr(backend, "_client", counted_client)
    await backend.delete_many([item.key for item in items] + ["pages/site/rev1/does-not-exist"])
    assert opens == 1

    monkeypatch.setattr(backend, "_client", real_client)
    assert await backend.exists("pages/site/rev1/file-0.html") is False
    assert await backend.exists("pages/site/rev1/file-24.html") is False


async def test_s3_batch_empty_inputs_open_no_client(wire_backend):
    wire, backend = wire_backend
    await backend.put_many([])
    await backend.delete_many([])
    assert wire.opened == 0


async def test_s3_put_many_supports_bytes_multipart_and_streams_on_one_client(wire_backend, chunks):
    wire, backend = wire_backend
    stored: dict[str, bytes] = {}
    multipart_keys: list[str] = []

    async def put_object(**kw):
        body = kw["Body"]
        raw = body if isinstance(body, bytes) else body.read()
        assert kw["ContentLength"] == len(raw)
        stored[kw["Key"]] = raw

    async def complete_multipart_upload(**kw):
        multipart_keys.append(kw["Key"])
        wire.completed = kw["MultipartUpload"]["Parts"]

    wire.put_object = put_object
    wire.complete_multipart_upload = complete_multipart_upload

    # Threshold is 6 bytes on wire_backend: small bytes and streams use put_object,
    # while large bytes switch to multipart — all on the same client context.
    await backend.put_many(
        [
            PutItem(key="small.txt", data=b"hi", content_type="text/plain"),
            PutItem(key="large.bin", data=b"0123456789", content_type="application/octet-stream"),
            PutItem(key="stream.txt", data=chunks(b"a", b"b"), content_type="text/plain", size=2),
        ],
        max_concurrency=1,
    )
    assert wire.opened == 1
    assert wire.closed == 1
    assert stored["small.txt"] == b"hi"
    assert stored["stream.txt"] == b"ab"
    assert multipart_keys == ["large.bin"]


async def test_s3_put_many_bounds_concurrency_and_validates(wire_backend):
    wire, backend = wire_backend
    active = 0
    peak = 0
    gate = asyncio.Event()

    async def put_object(**kw):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        if active >= 3:
            gate.set()
        active -= 1

    wire.put_object = put_object
    items = [PutItem(key=f"k/{i}", data=b"x") for i in range(12)]
    await backend.put_many(items, max_concurrency=3)
    assert peak <= 3
    assert wire.opened == 1

    with pytest.raises(ValueError, match="max_concurrency"):
        await backend.put_many([], max_concurrency=0)
    with pytest.raises(SizeMismatchError):
        await backend.put_many([PutItem(key="k/bad", data=b"abc", size=1)])


async def test_s3_delete_many_chunks_over_1000_keys_in_one_client(wire_backend):
    wire, backend = wire_backend
    chunks_seen: list[list[str]] = []

    async def delete_objects(**kw):
        objs = [o["Key"] for o in kw["Delete"]["Objects"]]
        assert kw["Delete"]["Quiet"] is True
        chunks_seen.append(objs)
        return {}

    wire.delete_objects = delete_objects
    keys = [f"pages/1/f-{i}" for i in range(2050)]
    await backend.delete_many(keys)

    assert [len(c) for c in chunks_seen] == [1000, 1000, 50]
    assert wire.opened == 1
    assert wire.closed == 1


async def test_s3_delete_many_ignores_nosuchkey_and_reports_partial_errors(wire_backend):
    wire, backend = wire_backend

    async def delete_objects_missing(**kw):
        return {"Errors": [{"Key": "gone.txt", "Code": "NoSuchKey", "Message": "Not found"}]}

    wire.delete_objects = delete_objects_missing
    await backend.delete_many(["gone.txt"])

    async def delete_objects_denied(**kw):
        return {
            "Errors": [
                {"Key": "locked.txt", "Code": "AccessDenied", "Message": "Forbidden"},
                {"Key": "gone.txt", "Code": "NoSuchKey", "Message": "Not found"},
            ]
        }

    wire.delete_objects = delete_objects_denied
    with pytest.raises(StorageBackendError, match=r"locked\.txt.*AccessDenied"):
        await backend.delete_many(["locked.txt", "gone.txt"])
