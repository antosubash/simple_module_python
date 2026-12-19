"""HTTP responses for file bytes and thumbnails, shared by the authenticated and
anonymous routes so both apply the same headers and the same safety rules."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse

from file_storage.backends.guard import require_backend
from file_storage.contracts.service import StorageNotFoundError
from file_storage.core import constants
from file_storage.files import thumbnail_metadata, thumbnails
from file_storage.files.downloads import content_disposition, presigned_download_url
from file_storage.files.media_types import is_active_content
from file_storage.files.ranges import file_body_response
from file_storage.files.service import FileStorageService
from file_storage.models import StoredFile


def etag_for(row: StoredFile, suffix: str = "") -> str:
    # A multipart upload has no checksum until the background job fills it in;
    # id + size still changes whenever the bytes can.
    tag = row.checksum_sha256 or f"{row.id.hex}-{row.size_bytes}"
    return f'"{tag}{suffix}"'


def not_found(t) -> HTTPException:
    """The uniform 404 body, so a miss never reveals why it missed."""
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={
            "code": constants.ErrorCode.NOT_FOUND,
            "message": t.t(constants.I18nKey.ERR_NOT_FOUND),
        },
    )


def sandbox_headers() -> dict[str, str]:
    """Headers that stop served bytes from running as the app's origin."""
    return {
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": constants.PUBLIC_CSP,
    }


def _headers(etag: str, cache_control: str) -> dict[str, str]:
    return {"ETag": etag, "Cache-Control": cache_control, **sandbox_headers()}


def _not_modified(request: Request, etag: str) -> bool:
    sent = request.headers.get("if-none-match", "")
    return etag in {part.strip().removeprefix("W/") for part in sent.split(",")}


async def thumbnail_response(
    service: FileStorageService,
    row: StoredFile,
    width: int | None,
    t,
    *,
    cache_control: str,
    request: Request | None = None,
) -> Response:
    """Serve ``row``'s resized variant; 404 for non-images, 422 if undecodable."""
    require_backend(service.backend, row)
    snapped = thumbnails.snap_width(width)
    etag = etag_for(row, f"-w{snapped}")
    headers = _headers(etag, cache_control)
    if (
        request is not None
        and _not_modified(request, etag)
        and thumbnails.is_thumbnailable(row.content_type)
    ):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    try:
        if request is not None and request.method == constants.HTTP_HEAD:
            size = await thumbnail_metadata.head_size_for_file(service, row, snapped)
            response = Response(media_type=constants.THUMBNAIL_CONTENT_TYPE, headers=headers)
            # Response's default length of zero would describe an empty variant.
            if size is None:
                del response.headers["Content-Length"]
            else:
                response.headers["Content-Length"] = str(size)
            return response
        data = await service.thumbnail(row, snapped)
    except (thumbnails.NotAnImageError, StorageNotFoundError) as exc:
        # A row whose object is gone is a miss, not a server error.
        raise not_found(t) from exc
    except thumbnails.UnreadableImageError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": constants.ErrorCode.BAD_IMAGE,
                "message": t.t(constants.I18nKey.ERR_BAD_IMAGE),
            },
        ) from exc
    return Response(content=data, media_type=constants.THUMBNAIL_CONTENT_TYPE, headers=headers)


async def public_file_response(
    service: FileStorageService, row: StoredFile, request: Request, t
) -> Response:
    """Serve a file already authorised as public.

    Active content (HTML, SVG, scripts) is forced to download and sandboxed,
    and is streamed even on presigning backends so these headers always apply;
    everything else may redirect to the backend's own URL.
    """
    require_backend(service.backend, row)
    max_age = constants.PUBLIC_MAX_AGE_SECONDS
    etag = etag_for(row)
    active = is_active_content(row.content_type)
    headers = _headers(etag, f"public, max-age={max_age}")
    if _not_modified(request, etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)

    if service.backend.supports_presigned_url and not active:
        url = await presigned_download_url(
            service.backend, row, service.settings.s3_presign_ttl_seconds, attachment=False
        )
        # A cached redirect must not outlive the signature it points at.
        redirect_age = min(max_age, service.settings.s3_presign_ttl_seconds // 2)
        return RedirectResponse(
            url=url,
            status_code=status.HTTP_302_FOUND,
            headers={**headers, "Cache-Control": f"public, max-age={redirect_age}"},
        )

    try:
        return await file_body_response(
            service.backend,
            row,
            request,
            headers={
                **headers,
                "Content-Disposition": content_disposition(row.filename, attachment=active),
            },
            etag=etag,
        )
    except StorageNotFoundError as exc:
        raise not_found(t) from exc


BINARY_SCHEMA: dict[str, str] = {"type": "string", "format": "binary"}

THUMBNAIL_OPENAPI_RESPONSES: dict[int | str, dict[str, Any]] = {
    status.HTTP_200_OK: {
        "description": "Thumbnail image",
        "content": {constants.THUMBNAIL_CONTENT_TYPE: {"schema": BINARY_SCHEMA}},
    },
}

PUBLIC_THUMBNAIL_OPENAPI_RESPONSES: dict[int | str, dict[str, Any]] = {
    **THUMBNAIL_OPENAPI_RESPONSES,
    status.HTTP_304_NOT_MODIFIED: {"description": "Not modified"},
}

BINARY_DOWNLOAD_OPENAPI_RESPONSES: dict[int | str, dict[str, Any]] = {
    status.HTTP_200_OK: {
        "description": "File content stream",
        "content": {"*/*": {"schema": BINARY_SCHEMA}},
    },
    status.HTTP_206_PARTIAL_CONTENT: {
        "description": "Partial file content stream",
        "content": {"*/*": {"schema": BINARY_SCHEMA}},
    },
    status.HTTP_302_FOUND: {"description": "Redirect to presigned download URL"},
    status.HTTP_416_RANGE_NOT_SATISFIABLE: {"description": "Range not satisfiable"},
}

PUBLIC_DOWNLOAD_OPENAPI_RESPONSES: dict[int | str, dict[str, Any]] = {
    **BINARY_DOWNLOAD_OPENAPI_RESPONSES,
    status.HTTP_304_NOT_MODIFIED: {"description": "Not modified"},
}
