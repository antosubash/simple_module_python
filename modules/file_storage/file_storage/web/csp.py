"""CSP ``connect-src`` origins for direct-to-bucket uploads (#454)."""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from file_storage.core import constants

if TYPE_CHECKING:
    from fastapi import FastAPI

    from file_storage.core.settings import FileStorageSettings


@lru_cache(maxsize=32)
def _regional_s3_hostname(region: str) -> str:
    from botocore.loaders import create_loader
    from botocore.regions import EndpointResolver

    resolver = EndpointResolver(create_loader().load_data("endpoints"))
    endpoint = resolver.construct_endpoint("s3", region)
    # botocore knows no partition for the region: it presigns the aws pattern.
    return endpoint["hostname"] if endpoint else f"s3.{region}.amazonaws.com"


def s3_connect_origins(settings: FileStorageSettings) -> list[str]:
    """Origins a browser PUTs S3 parts to; empty unless the backend is S3.

    A custom endpoint (MinIO, R2) contributes its own origin, taken from
    ``s3_public_endpoint_url`` when set. ``virtual`` also allows
    ``<bucket>.<host>``; the endpoint origin remains allowed for botocore's
    path-style fallbacks (e.g. dotted buckets over HTTPS or IP endpoints).
    With none, botocore presigns AWS URLs, so the bucket's virtual-hosted names
    are allowed, plus the partition's regional host for ``path`` style.
    """
    if settings.backend != constants.BackendId.S3:
        return []
    bucket = settings.s3_bucket
    endpoint = settings.presign_endpoint_url()
    if endpoint:
        parts = urlsplit(endpoint)
        if not (parts.scheme and parts.netloc):
            return []
        origins = [f"{parts.scheme}://{parts.netloc}"]
        if settings.s3_addressing_style == "virtual":
            origins.append(f"{parts.scheme}://{bucket}.{parts.netloc}")
        return origins
    region = settings.s3_region
    if settings.s3_addressing_style == "path":
        return [f"https://{_regional_s3_hostname(region)}", "https://s3.amazonaws.com"]
    return [
        f"https://{bucket}.s3.{region}.amazonaws.com",
        f"https://{bucket}.s3.amazonaws.com",
    ]


def connect_src_provider(app: FastAPI) -> list[tuple[str, str]]:
    services = getattr(app.state, "file_storage", None)
    if services is None:
        return []
    return [("connect-src", origin) for origin in s3_connect_origins(services.settings)]
