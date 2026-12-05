"""S3-compatible storage backend (AWS S3, MinIO, Cloudflare R2, ...).

``aioboto3`` is imported lazily at backend construction so the module loads
even when the optional S3 extra isn't installed; the failure mode is a clear
:class:`ConfigurationError` at boot rather than a confusing import error.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from file_storage.backends import register_backend
from file_storage.backends.s3_multipart import S3MultipartMixin
from file_storage.contracts.service import (
    ConfigurationError,
    PutItem,
    StorageBackendError,
    StorageError,
    StorageNotFoundError,
)
from file_storage.core import constants
from file_storage.core.settings import FileStorageSettings

_MISSING_S3_EXTRA = (
    "S3 backend requires the 'aioboto3' package. Install with: uv add --optional s3 aioboto3"
)


@dataclass(frozen=True)
class S3OriginSettings:
    """Origin settings captured with the running S3 client configuration."""

    s3_endpoint_url: str
    s3_public_endpoint_url: str
    s3_bucket: str
    s3_region: str
    s3_addressing_style: Literal["auto", "path", "virtual"]


class S3Backend(S3MultipartMixin):
    """S3-compatible object storage.

    Each operation opens an ``aioboto3`` client context; a server-side
    multipart upload shares that client through completion or abort. We
    do not hold one long-lived client across requests because
    aioboto3 client contexts are per-event-loop and tests run multiple loops.
    """

    backend_id = constants.BackendId.S3
    supports_presigned_url = True

    def __init__(
        self,
        *,
        bucket: str,
        region: str,
        client_kwargs: dict[str, Any],
        public_endpoint_url: str = "",
        addressing_style: Literal["auto", "path", "virtual"] = "auto",
        multipart_threshold_bytes: int = constants.DEFAULT_DIRECT_UPLOAD_THRESHOLD_BYTES,
        multipart_part_size_bytes: int = constants.DEFAULT_PART_SIZE_BYTES,
    ) -> None:
        try:
            import aioboto3
        except ImportError as exc:
            raise ConfigurationError(_MISSING_S3_EXTRA) from exc
        self._aioboto3 = aioboto3
        self._session = aioboto3.Session()
        self.bucket = bucket
        self.region = region
        self.client_kwargs = client_kwargs
        self.public_endpoint_url = public_endpoint_url
        self.origin_settings = S3OriginSettings(
            s3_endpoint_url=client_kwargs.get("endpoint_url", ""),
            s3_public_endpoint_url=public_endpoint_url,
            s3_bucket=bucket,
            s3_region=region,
            s3_addressing_style=addressing_style,
        )
        self.multipart_threshold_bytes = multipart_threshold_bytes
        self.multipart_part_size_bytes = multipart_part_size_bytes

    def _client(self):
        return self._session.client("s3", **self.client_kwargs)

    async def put(
        self,
        key: str,
        stream: AsyncIterator[bytes],
        *,
        content_type: str,
        size: int,
    ) -> None:
        from file_storage.backends.s3_put import put_stream

        await put_stream(self, key, stream, content_type, size)

    async def get(self, key: str) -> AsyncIterator[bytes]:
        return await _open(self._stream(key, {}))

    async def get_range(self, key: str, start: int, end: int) -> AsyncIterator[bytes]:
        return await _open(self._stream(key, {"Range": f"bytes={start}-{end}"}))

    async def _stream(self, key: str, extra: dict[str, str]) -> AsyncGenerator[bytes]:
        """Stream ``get_object``'s body in ``DEFAULT_CHUNK_SIZE`` reads.

        Never ``Body.read()`` without a size: that buffers the whole object,
        and these can be multi-GB rasters. The client and the HTTP body stay
        open only while the generator runs; closing it — exhaustion, an
        error, or the server cancelling on client disconnect — releases both.
        """
        try:
            async with self._client() as client:
                try:
                    resp = await client.get_object(Bucket=self.bucket, Key=key, **extra)
                except Exception as exc:
                    if _is_not_found(exc):
                        raise StorageNotFoundError(key) from exc
                    raise StorageBackendError(f"S3 get_object failed: {exc}") from exc
                body = resp["Body"]
                try:
                    while chunk := await body.read(constants.DEFAULT_CHUNK_SIZE):
                        yield chunk
                finally:
                    body.close()
        except StorageError:
            raise
        except Exception as exc:
            raise StorageBackendError(f"S3 get_object stream failed: {exc}") from exc

    async def delete(self, key: str) -> None:
        try:
            async with self._client() as client:
                await client.delete_object(Bucket=self.bucket, Key=key)
        except Exception as exc:
            raise StorageBackendError(f"S3 delete_object failed: {exc}") from exc

    async def put_many(
        self,
        items: Iterable[PutItem],
        *,
        max_concurrency: int = 16,
    ) -> None:
        from file_storage.backends.s3_batch import put_many as s3_put_many

        await s3_put_many(self, items, max_concurrency=max_concurrency)

    async def delete_many(self, keys: Iterable[str]) -> None:
        from file_storage.backends.s3_batch import delete_many as s3_delete_many

        await s3_delete_many(self, keys)

    async def list_stale_objects(self, cutoff: datetime) -> AsyncIterator[str]:
        """Yield keys last modified before the reconciliation cutoff."""
        async with self._client() as client:
            pages = client.get_paginator("list_objects_v2")
            async for page in pages.paginate(Bucket=self.bucket):
                for obj in page.get("Contents", []):
                    if obj["LastModified"] < cutoff:
                        yield obj["Key"]

    async def exists(self, key: str) -> bool:
        try:
            async with self._client() as client:
                await client.head_object(Bucket=self.bucket, Key=key)
                return True
        except Exception as exc:
            if _is_not_found(exc):
                return False
            raise StorageBackendError(f"S3 head_object failed: {exc}") from exc

    async def presigned_get_url(
        self,
        key: str,
        ttl_seconds: int,
        *,
        content_disposition: str | None = None,
        content_type: str | None = None,
    ) -> str:
        params: dict[str, str] = {"Bucket": self.bucket, "Key": key}
        # Signed into the URL, so S3 answers with these headers instead of the
        # object's stored metadata — without them the browser names the file
        # after its storage key (GH #489).
        if content_disposition:
            params["ResponseContentDisposition"] = content_disposition
        if content_type:
            params["ResponseContentType"] = content_type
        try:
            async with self._presign_client() as client:
                return await client.generate_presigned_url(
                    "get_object", Params=params, ExpiresIn=ttl_seconds
                )
        except Exception as exc:
            raise StorageBackendError(f"presign failed: {exc}") from exc


async def _open(stream: AsyncGenerator[bytes]) -> AsyncIterator[bytes]:
    """Start ``stream`` now so a missing key raises before any response begins.

    Pulling the first chunk sends ``get_object``; a ``StorageNotFoundError``
    therefore surfaces from the awaited ``get``/``get_range`` call, where the
    endpoints turn it into a 404, instead of after a 200 is already on the wire.
    """
    iterator = aiter(stream)
    try:
        first = await anext(iterator)
    except StopAsyncIteration:
        return _chain(None, iterator)
    return _chain(first, iterator)


async def _chain(first: bytes | None, rest: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    try:
        if first is not None:
            yield first
        async for chunk in rest:
            yield chunk
    finally:
        await rest.aclose()


def _is_not_found(exc: Exception) -> bool:
    """Detect a 404 from botocore's heterogeneous error shapes."""
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        code = response.get("Error", {}).get("Code")
        if code in {"NoSuchKey", "404", "NotFound"}:
            return True
    return getattr(exc, "__class__", type(exc)).__name__ in {
        "NoSuchKey",
        "ClientError",
    } and "404" in str(exc)


@register_backend(constants.BackendId.S3)
def _build(settings: FileStorageSettings) -> S3Backend:
    if not settings.s3_bucket or not settings.s3_region:
        raise ConfigurationError("S3 backend requires s3_bucket and s3_region.")
    client_kwargs: dict[str, Any] = {"region_name": settings.s3_region}
    if settings.s3_endpoint_url:
        client_kwargs["endpoint_url"] = settings.s3_endpoint_url
    if settings.s3_access_key_id and settings.s3_secret_access_key:
        client_kwargs["aws_access_key_id"] = settings.s3_access_key_id
        client_kwargs["aws_secret_access_key"] = settings.s3_secret_access_key
    try:
        from botocore.config import Config
    except ImportError as exc:
        raise ConfigurationError(_MISSING_S3_EXTRA) from exc
    # Without an explicit version, botocore presigns SigV2 for custom endpoints.
    client_kwargs["config"] = Config(
        signature_version=settings.s3_signature_version,
        s3={"addressing_style": settings.s3_addressing_style},
    )
    return S3Backend(
        bucket=settings.s3_bucket,
        region=settings.s3_region,
        client_kwargs=client_kwargs,
        public_endpoint_url=settings.s3_public_endpoint_url,
        addressing_style=settings.s3_addressing_style,
        multipart_threshold_bytes=settings.direct_upload_threshold_bytes,
        multipart_part_size_bytes=settings.multipart_part_size_bytes,
    )
