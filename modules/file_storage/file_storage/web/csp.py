"""CSP ``connect-src`` origins for direct-to-bucket uploads (#454)."""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from file_storage.core import constants

if TYPE_CHECKING:
    from fastapi import FastAPI

    from file_storage.core.settings import FileStorageSettings


def s3_connect_origins(settings: FileStorageSettings) -> list[str]:
    """Origins a browser PUTs S3 parts to; empty unless the backend is S3.

    A custom endpoint (MinIO, R2) contributes its own origin, taken from
    ``s3_public_endpoint_url`` when set, or ``<bucket>.<host>`` when
    ``s3_addressing_style`` is ``virtual``. With none, botocore presigns AWS
    URLs, so the bucket's virtual-hosted names are allowed, plus the regional
    host for ``path`` style.
    """
    if settings.backend != constants.BackendId.S3:
        return []
    bucket = settings.s3_bucket
    endpoint = settings.presign_endpoint_url()
    if endpoint:
        parts = urlsplit(endpoint)
        if not (parts.scheme and parts.netloc):
            return []
        host = (
            f"{bucket}.{parts.netloc}"
            if settings.s3_addressing_style == "virtual"
            else parts.netloc
        )
        return [f"{parts.scheme}://{host}"]
    region = settings.s3_region
    if settings.s3_addressing_style == "path":
        return [f"https://s3.{region}.amazonaws.com", "https://s3.amazonaws.com"]
    return [
        f"https://{bucket}.s3.{region}.amazonaws.com",
        f"https://{bucket}.s3.amazonaws.com",
    ]


def connect_src_provider(app: FastAPI) -> list[tuple[str, str]]:
    services = getattr(app.state, "file_storage", None)
    if services is None:
        return []
    return [("connect-src", origin) for origin in s3_connect_origins(services.settings)]
