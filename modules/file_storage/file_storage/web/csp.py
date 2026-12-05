"""CSP ``connect-src`` origins for direct-to-bucket uploads (#454)."""

from __future__ import annotations

from contextlib import closing
from functools import lru_cache
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from file_storage.backends.s3 import S3Backend
from file_storage.core import constants
from file_storage.core.settings import FileStorageSettings

if TYPE_CHECKING:
    from fastapi import FastAPI

    from file_storage.backends.s3 import S3OriginSettings


@lru_cache(maxsize=32)
def _aws_path_style_origin(region: str) -> str | None:
    """Origin botocore presigns path-style AWS URLs for in ``region``.

    Asking botocore (offline) keeps partition, FIPS and legacy-region rules in
    one place instead of mirroring its endpoint resolution here.
    """
    import botocore.session
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError

    try:
        with closing(
            botocore.session.get_session().create_client(
                "s3",
                region_name=region,
                # Auto SDK defaults can probe EC2 metadata even with explicit credentials.
                config=Config(s3={"addressing_style": "path"}, defaults_mode="standard"),
                aws_access_key_id="csp",
                aws_secret_access_key="csp",  # placeholder: only signs locally, never sent
            )
        ) as client:
            url = urlsplit(
                client.generate_presigned_url("put_object", Params={"Bucket": "b", "Key": "k"})
            )
    except (BotoCoreError, ValueError):
        # Cache invalid regions too, so response-time CSP evaluation stays fail-closed.
        return None
    return f"{url.scheme}://{url.netloc}"


def s3_connect_origins(settings: FileStorageSettings | S3OriginSettings) -> list[str]:
    """Origins a browser PUTs S3 parts to; empty unless the backend is S3.

    A custom endpoint (MinIO, R2) contributes its own origin, taken from
    ``s3_public_endpoint_url`` when set. ``virtual`` also allows
    ``<bucket>.<host>``; the endpoint origin remains allowed for botocore's
    path-style fallbacks (e.g. dotted buckets over HTTPS or IP endpoints).
    With none, ``path`` allows botocore's resolved AWS origin plus the global
    S3 origin (deduplicated); other styles allow the bucket's virtual-hosted names.
    """
    if isinstance(settings, FileStorageSettings) and settings.backend != constants.BackendId.S3:
        return []
    bucket = settings.s3_bucket
    endpoint = settings.s3_public_endpoint_url or settings.s3_endpoint_url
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
        origin = _aws_path_style_origin(region)
        return list(dict.fromkeys([origin, "https://s3.amazonaws.com"])) if origin else []
    return [
        f"https://{bucket}.s3.{region}.amazonaws.com",
        f"https://{bucket}.s3.amazonaws.com",
    ]


def connect_src_provider(app: FastAPI) -> list[tuple[str, str]]:
    services = getattr(app.state, "file_storage", None)
    if services is None or not isinstance(services.backend, S3Backend):
        return []
    return [
        ("connect-src", origin) for origin in s3_connect_origins(services.backend.origin_settings)
    ]
