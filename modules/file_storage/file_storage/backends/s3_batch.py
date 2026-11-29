"""Batch put and delete operations on a single S3 client context (#1304)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterable
from typing import TYPE_CHECKING, Any

from file_storage.backends.s3_put import put_stream
from file_storage.contracts.service import PutItem, StorageBackendError
from file_storage.core import constants
from file_storage.multipart.support import SizeMismatchError

if TYPE_CHECKING:
    from file_storage.backends.s3 import S3Backend

S3_DELETE_OBJECTS_MAX_KEYS = 1000


async def _bytes_stream(data: bytes) -> AsyncIterator[bytes]:
    if data:
        yield data


def _validate_items(batch: list[PutItem]) -> None:
    for item in batch:
        if item.size is not None and item.size < 0:
            raise ValueError("size must be nonnegative (0 means unknown)")
        if isinstance(item.data, bytes) and item.size is not None and item.size != len(item.data):
            raise SizeMismatchError(item.size, len(item.data))


async def put_many(
    backend: S3Backend,
    items: Iterable[PutItem],
    *,
    max_concurrency: int = 16,
) -> None:
    """Upload ``items`` using one S3 client context and bounded concurrency."""
    if max_concurrency < 1:
        raise ValueError("max_concurrency must be at least 1")
    batch = list(items)
    if not batch:
        return
    _validate_items(batch)

    threshold = min(backend.multipart_threshold_bytes, constants.MAX_S3_PART_SIZE_BYTES)
    sem = asyncio.Semaphore(max_concurrency)

    async with backend._client() as client:

        async def _upload_one(item: PutItem) -> None:
            async with sem:
                if isinstance(item.data, bytes):
                    raw = item.data
                    if len(raw) <= threshold:
                        try:
                            await client.put_object(
                                Bucket=backend.bucket,
                                Key=item.key,
                                Body=raw,
                                ContentType=item.content_type,
                                ContentLength=len(raw),
                            )
                        except Exception as exc:
                            raise StorageBackendError(
                                f"S3 put_object failed for {item.key!r}: {exc}"
                            ) from exc
                        return
                    await put_stream(
                        backend,
                        item.key,
                        _bytes_stream(raw),
                        item.content_type,
                        len(raw),
                        client=client,
                    )
                    return

                await put_stream(
                    backend,
                    item.key,
                    item.data,
                    item.content_type,
                    0 if item.size is None else item.size,
                    client=client,
                )

        tasks = [asyncio.create_task(_upload_one(item)) for item in batch]
        try:
            await asyncio.gather(*tasks)
        except BaseException:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise


async def delete_many(backend: S3Backend, keys: Iterable[str]) -> None:
    """Delete ``keys`` in S3 ``DeleteObjects`` batches of up to 1,000 keys."""
    key_list = list(keys)
    if not key_list:
        return

    failures: list[str] = []
    async with backend._client() as client:
        for start in range(0, len(key_list), S3_DELETE_OBJECTS_MAX_KEYS):
            chunk = key_list[start : start + S3_DELETE_OBJECTS_MAX_KEYS]
            try:
                resp: dict[str, Any] = await client.delete_objects(
                    Bucket=backend.bucket,
                    Delete={"Objects": [{"Key": key} for key in chunk], "Quiet": True},
                )
            except Exception as exc:
                raise StorageBackendError(f"S3 delete_objects failed: {exc}") from exc
            for err in resp.get("Errors") or ():
                code = err.get("Code", "Unknown")
                if code == "NoSuchKey":
                    continue
                key = err.get("Key", "<unknown>")
                message = err.get("Message", "")
                failures.append(f"{key} ({code}: {message})" if message else f"{key} ({code})")

    if failures:
        sample = ", ".join(failures[:5])
        suffix = f" (+{len(failures) - 5} more)" if len(failures) > 5 else ""
        raise StorageBackendError(
            f"S3 delete_objects failed for {len(failures)} key(s): {sample}{suffix}"
        )
