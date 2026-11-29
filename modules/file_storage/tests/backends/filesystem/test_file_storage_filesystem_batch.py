"""Batch put_many and delete_many on FilesystemBackend (#1304)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from file_storage.backends.filesystem import FilesystemBackend
from file_storage.contracts import PutItem, StorageBackendError
from file_storage.multipart.support import SizeMismatchError


async def _stream(data: bytes) -> AsyncIterator[bytes]:
    yield data


async def _read(backend: FilesystemBackend, key: str) -> bytes:
    return b"".join([chunk async for chunk in await backend.get(key)])


async def test_filesystem_put_many_and_delete_many_roundtrip(tmp_path):
    backend = FilesystemBackend(root=tmp_path)
    items = [
        PutItem(key="pages/1/index.html", data=b"<h1>hi</h1>", content_type="text/html"),
        PutItem(
            key="pages/1/app.js", data=_stream(b"console.log(1)"), content_type="text/javascript"
        ),
        PutItem(key="pages/1/empty.txt", data=b"", content_type="text/plain"),
    ]
    await backend.put_many(items, max_concurrency=2)

    assert await _read(backend, "pages/1/index.html") == b"<h1>hi</h1>"
    assert await _read(backend, "pages/1/app.js") == b"console.log(1)"
    assert await _read(backend, "pages/1/empty.txt") == b""

    await backend.delete_many(["pages/1/index.html", "pages/1/missing.txt", "pages/1/app.js"])
    assert await backend.exists("pages/1/index.html") is False
    assert await backend.exists("pages/1/app.js") is False
    assert await backend.exists("pages/1/empty.txt") is True


async def test_filesystem_batch_empty_inputs_are_noops(tmp_path):
    backend = FilesystemBackend(root=tmp_path)
    await backend.put_many([])
    await backend.delete_many([])


async def test_filesystem_put_many_validation(tmp_path):
    backend = FilesystemBackend(root=tmp_path)
    with pytest.raises(ValueError, match="max_concurrency"):
        await backend.put_many([], max_concurrency=0)
    with pytest.raises(ValueError, match="nonnegative"):
        await backend.put_many([PutItem(key="ab/x", data=b"a", size=-1)])
    with pytest.raises(SizeMismatchError):
        await backend.put_many([PutItem(key="ab/x", data=b"abc", size=99)])
    with pytest.raises(StorageBackendError):
        await backend.put_many([PutItem(key="../escape", data=b"x")])


async def test_filesystem_put_many_rejects_stream_size_mismatch_and_preserves_existing(tmp_path):
    backend = FilesystemBackend(root=tmp_path)
    await backend.put_many([PutItem(key="ab/keep.bin", data=b"original")])

    with pytest.raises(SizeMismatchError):
        await backend.put_many([PutItem(key="ab/keep.bin", data=_stream(b"short"), size=10)])
    assert await _read(backend, "ab/keep.bin") == b"original"

    with pytest.raises(SizeMismatchError):
        await backend.put_many([PutItem(key="ab/keep.bin", data=_stream(b"way-too-long"), size=4)])
    assert await _read(backend, "ab/keep.bin") == b"original"
