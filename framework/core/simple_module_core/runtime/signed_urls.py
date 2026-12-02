"""HMAC-signed and temporary signed URLs.

Pure HMAC URLs are **multi-use bearer capabilities** until ``expires``: anyone
who holds the URL can replay it within its lifetime. Use a database-backed
nonce or token table when an action must be single-use or individually
revocable.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import posixpath
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

from simple_module_core.runtime.crypto import derive_key
from simple_module_core.runtime.datetimes import aware, utcnow

SIGNED_URL_KDF_INFO = b"simple-module/v1/core/signed-url"
SIGNATURE_PARAM = "signature"
EXPIRES_PARAM = "expires"
DEFAULT_MAX_TTL = timedelta(days=30)

_POSITIVE_INT_RE = re.compile(r"^\d+$")
_PATH_SAFE_CHARS = "/:@!$&'()*+,;=-._~"

QueryParams = Mapping[str, str | Sequence[str]] | Sequence[tuple[str, str]]


class SignedUrlErrorCode(StrEnum):
    """Structured failure codes for signed-URL verification."""

    MISSING_SIGNATURE = "missing_signature"
    INVALID_SIGNATURE = "invalid_signature"
    MISSING_EXPIRES = "missing_expires"
    INVALID_EXPIRES = "invalid_expires"
    EXPIRED = "expired"


class SignedUrlError(Exception):
    """Raised when a signed URL fails verification."""

    def __init__(self, code: SignedUrlErrorCode, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class SignedUrlVerification:
    """Verified attributes of an authenticated signed URL."""

    purpose: str
    method: str
    path: str
    tenant_id: str | None
    expires_at: datetime | None
    params: tuple[tuple[str, str], ...]
    key_index: int


def _require_non_blank(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must not be blank")
    return value


def _normalize_path(path: str) -> str:
    if not path:
        return "/"
    decoded = unquote(path)
    trailing_slash = decoded.endswith("/") and decoded != "/"
    normalized = posixpath.normpath(decoded if decoded.startswith("/") else f"/{decoded}")
    if normalized.startswith("//"):
        normalized = "/" + normalized.lstrip("/")
    if trailing_slash and not normalized.endswith("/"):
        normalized += "/"
    return quote(normalized, safe=_PATH_SAFE_CHARS)


def _normalize_secrets(secrets: str | Sequence[str]) -> tuple[str, ...]:
    items = (secrets,) if isinstance(secrets, str) else tuple(secrets)
    valid = tuple(s for s in items if isinstance(s, str) and s.strip())
    if not valid:
        raise ValueError("At least one non-blank signing secret is required")
    return valid


def _flatten_params(params: QueryParams | None) -> list[tuple[str, str]]:
    if params is None:
        return []
    if not isinstance(params, Mapping):
        return [(str(k), str(v)) for k, v in params]
    return [
        (str(key), value if isinstance(value, str) else str(item))
        for key, value in params.items()
        for item in ((value,) if isinstance(value, str) else value)
    ]


def _canonical_payload(
    purpose: str,
    method: str,
    path: str,
    tenant_id: str | None,
    params: Sequence[tuple[str, str]],
) -> bytes:
    sorted_pairs = [[k, v] for k, v in sorted(params)]
    return json.dumps(
        ["v1", purpose, method, path, tenant_id or None, sorted_pairs],
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")


def _compute_signature(secret: str, payload: bytes) -> str:
    key = derive_key(secret, SIGNED_URL_KDF_INFO)
    digest = hmac.new(key, payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _build_signed(
    url: str,
    secret: str,
    purpose: str,
    method: str,
    tenant_id: str | None,
    extra_params: list[tuple[str, str]],
) -> str:
    _require_non_blank(purpose, "Signed URL purpose")
    normalized_method = _require_non_blank(method, "HTTP method").strip().upper()
    parts = urlsplit(url)
    query_pairs = [*parse_qsl(parts.query, keep_blank_values=True), *extra_params]
    if any(k == SIGNATURE_PARAM for k, _ in query_pairs):
        raise ValueError(f"Query parameter {SIGNATURE_PARAM!r} is reserved for signed URLs")
    payload = _canonical_payload(
        purpose, normalized_method, _normalize_path(parts.path), tenant_id, query_pairs
    )
    signature = _compute_signature(secret, payload)
    final_pairs = [*query_pairs, (SIGNATURE_PARAM, signature)]
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", urlencode(final_pairs), ""))


def sign_url(
    url: str,
    *,
    secret: str,
    purpose: str,
    method: str = "GET",
    tenant_id: str | None = None,
    params: QueryParams | None = None,
) -> str:
    """Sign *url* without an expiration timestamp (permanent signed URL)."""
    return _build_signed(url, secret, purpose, method, tenant_id, _flatten_params(params))


def sign_temporary_url(
    url: str,
    *,
    secret: str,
    purpose: str,
    expires_in: timedelta | int | float | None = None,
    expires_at: datetime | None = None,
    max_ttl: timedelta | None = DEFAULT_MAX_TTL,
    method: str = "GET",
    tenant_id: str | None = None,
    params: QueryParams | None = None,
    now: datetime | None = None,
) -> str:
    """Sign *url* with a mandatory ``expires`` Unix timestamp."""
    if (expires_in is None) == (expires_at is None):
        raise ValueError("Provide exactly one of expires_in or expires_at")
    current = aware(now) if now is not None else utcnow()
    if expires_in is not None:
        delta = expires_in if isinstance(expires_in, timedelta) else timedelta(seconds=expires_in)
        if delta <= timedelta(0):
            raise ValueError("expires_in must be positive")
        target = current + delta
    else:
        assert expires_at is not None
        target = aware(expires_at)
        delta = target - current
        if delta <= timedelta(0):
            raise ValueError("expires_at must be in the future")
    if max_ttl is not None:
        if max_ttl <= timedelta(0):
            raise ValueError("max_ttl must be positive")
        if delta > max_ttl:
            raise ValueError(f"Requested TTL ({delta}) exceeds maximum allowed TTL ({max_ttl})")

    parts = urlsplit(url)
    extra = _flatten_params(params)
    existing = parse_qsl(parts.query, keep_blank_values=True)
    if any(k == EXPIRES_PARAM for k, _ in (*existing, *extra)):
        raise ValueError(f"Query parameter {EXPIRES_PARAM!r} is managed by sign_temporary_url")
    expires_ts = int(target.timestamp()) + (1 if target.microsecond else 0)
    extra.append((EXPIRES_PARAM, str(expires_ts)))
    return _build_signed(url, secret, purpose, method, tenant_id, extra)


def _validate_expires(
    signed_pairs: list[tuple[str, str]], *, allow_permanent: bool, now: datetime | None
) -> datetime | None:
    expires_values = [v for k, v in signed_pairs if k == EXPIRES_PARAM]
    if len(expires_values) > 1:
        raise SignedUrlError(SignedUrlErrorCode.INVALID_EXPIRES, "Duplicate expires parameter")
    if not expires_values:
        if not allow_permanent:
            raise SignedUrlError(
                SignedUrlErrorCode.MISSING_EXPIRES, "Signed URL is missing required expiration"
            )
        return None
    raw_expires = expires_values[0]
    if not _POSITIVE_INT_RE.fullmatch(raw_expires):
        raise SignedUrlError(SignedUrlErrorCode.INVALID_EXPIRES, "Invalid expires timestamp")
    try:
        expires_dt = datetime.fromtimestamp(int(raw_expires), tz=UTC)
    except (OverflowError, OSError, ValueError) as exc:
        raise SignedUrlError(
            SignedUrlErrorCode.INVALID_EXPIRES, "Invalid expires timestamp"
        ) from exc
    current = aware(now) if now is not None else utcnow()
    if current >= expires_dt:
        raise SignedUrlError(SignedUrlErrorCode.EXPIRED, "Signed URL has expired")
    return expires_dt


def verify_signed_url(
    url: str,
    *,
    secrets: str | Sequence[str],
    purpose: str,
    method: str = "GET",
    tenant_id: str | None = None,
    allow_permanent: bool = False,
    now: datetime | None = None,
) -> SignedUrlVerification:
    """Verify *url*'s HMAC signature and expiration, returning structured details."""
    _require_non_blank(purpose, "Signed URL purpose")
    normalized_method = _require_non_blank(method, "HTTP method").strip().upper()
    secret_list = _normalize_secrets(secrets)
    parts = urlsplit(url)
    normalized_path = _normalize_path(parts.path)
    all_pairs = parse_qsl(parts.query, keep_blank_values=True)

    signatures = [v for k, v in all_pairs if k == SIGNATURE_PARAM]
    if not signatures:
        raise SignedUrlError(SignedUrlErrorCode.MISSING_SIGNATURE, "Missing signature parameter")
    if len(signatures) > 1:
        raise SignedUrlError(SignedUrlErrorCode.INVALID_SIGNATURE, "Duplicate signature parameter")
    provided_sig = signatures[0]

    signed_pairs = [(k, v) for k, v in all_pairs if k != SIGNATURE_PARAM]
    payload = _canonical_payload(
        purpose, normalized_method, normalized_path, tenant_id, signed_pairs
    )
    matched_index = next(
        (
            idx
            for idx, s in enumerate(secret_list)
            if hmac.compare_digest(_compute_signature(s, payload), provided_sig)
        ),
        None,
    )
    if matched_index is None:
        raise SignedUrlError(SignedUrlErrorCode.INVALID_SIGNATURE, "Invalid URL signature")

    expires_dt = _validate_expires(signed_pairs, allow_permanent=allow_permanent, now=now)
    return SignedUrlVerification(
        purpose=purpose,
        method=normalized_method,
        path=normalized_path,
        tenant_id=tenant_id or None,
        expires_at=expires_dt,
        params=tuple(sorted(signed_pairs)),
        key_index=matched_index,
    )


__all__ = [
    "DEFAULT_MAX_TTL",
    "EXPIRES_PARAM",
    "SIGNATURE_PARAM",
    "SIGNED_URL_KDF_INFO",
    "QueryParams",
    "SignedUrlError",
    "SignedUrlErrorCode",
    "SignedUrlVerification",
    "sign_temporary_url",
    "sign_url",
    "verify_signed_url",
]
