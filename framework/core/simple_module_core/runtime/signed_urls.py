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
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from simple_module_core.runtime.crypto import derive_key
from simple_module_core.runtime.datetimes import aware, utcnow

SIGNED_URL_KDF_INFO = b"simple-module/v1/core/signed-url"
SIGNATURE_PARAM = "signature"
EXPIRES_PARAM = "expires"
DEFAULT_MAX_TTL = timedelta(days=30)

_POSITIVE_INT_RE = re.compile(r"^\d+$")
_RESERVED_PARAMS = frozenset({SIGNATURE_PARAM, EXPIRES_PARAM})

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


def _canonical_path(path: str, *, decode: bool) -> str:
    value = unquote(path) if decode else path
    return "/" if not value else (value if value.startswith("/") else f"/{value}")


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
        (str(k), v if isinstance(v, str) else str(i))
        for k, v in params.items()
        for i in ((v,) if isinstance(v, str) else v)
    ]


def _canonical_payload(
    purpose: str, method: str, path: str, tenant_id: str | None, params: Sequence[tuple[str, str]]
) -> bytes:
    # Stable key-only sort: distinct keys reorder freely; repeated keys keep order.
    ordered = [[k, v] for k, v in sorted(params, key=lambda pair: pair[0])]
    return json.dumps(
        ["v1", purpose, method, path, tenant_id or None, ordered],
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")


def _compute_signature(secret: str, payload: bytes) -> bytes:
    digest = hmac.new(derive_key(secret, SIGNED_URL_KDF_INFO), payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=")


def _build_signed(
    url: str,
    secret: str,
    purpose: str,
    method: str,
    tenant_id: str | None,
    extra_params: list[tuple[str, str]],
    *,
    expires_ts: int | None = None,
) -> str:
    _require_non_blank(purpose, "Signed URL purpose")
    norm_method = _require_non_blank(method, "HTTP method").strip().upper()
    parts = urlsplit(url)
    pairs = [*parse_qsl(parts.query, keep_blank_values=True), *extra_params]
    for key, _ in pairs:
        if key in _RESERVED_PARAMS:
            raise ValueError(f"Query parameter {key!r} is reserved for signed URLs")
    if expires_ts is not None:
        pairs.append((EXPIRES_PARAM, str(expires_ts)))
    payload = _canonical_payload(
        purpose, norm_method, _canonical_path(parts.path, decode=True), tenant_id, pairs
    )
    sig = _compute_signature(secret, payload).decode("ascii")
    return urlunsplit(
        (
            parts.scheme,
            parts.netloc,
            parts.path or "/",
            urlencode([*pairs, (SIGNATURE_PARAM, sig)]),
            "",
        )
    )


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
        target = current + delta
    else:
        assert expires_at is not None
        target = aware(expires_at)
        delta = target - current
    if delta <= timedelta(0):
        raise ValueError(
            "expires_in must be positive"
            if expires_in is not None
            else "expires_at must be in the future"
        )
    if max_ttl is not None:
        if max_ttl <= timedelta(0):
            raise ValueError("max_ttl must be positive")
        if delta > max_ttl:
            raise ValueError(f"Requested TTL ({delta}) exceeds maximum allowed TTL ({max_ttl})")

    expires_ts = int(target.timestamp())
    if target.microsecond and (
        max_ttl is None or (datetime.fromtimestamp(expires_ts + 1, tz=UTC) - current) <= max_ttl
    ):
        expires_ts += 1
    if datetime.fromtimestamp(expires_ts, tz=UTC) <= current:
        raise ValueError("Requested TTL cannot be represented within max_ttl")

    return _build_signed(
        url, secret, purpose, method, tenant_id, _flatten_params(params), expires_ts=expires_ts
    )


def _validate_expires(
    pairs: list[tuple[str, str]], *, allow_permanent: bool, now: datetime | None
) -> datetime | None:
    vals = [v for k, v in pairs if k == EXPIRES_PARAM]
    if len(vals) > 1:
        raise SignedUrlError(SignedUrlErrorCode.INVALID_EXPIRES, "Duplicate expires parameter")
    if not vals:
        if not allow_permanent:
            raise SignedUrlError(SignedUrlErrorCode.MISSING_EXPIRES, "Missing required expiration")
        return None
    if not _POSITIVE_INT_RE.fullmatch(vals[0]):
        raise SignedUrlError(SignedUrlErrorCode.INVALID_EXPIRES, "Invalid expires timestamp")
    try:
        expires_dt = datetime.fromtimestamp(int(vals[0]), tz=UTC)
    except (OverflowError, OSError, ValueError) as exc:
        raise SignedUrlError(SignedUrlErrorCode.INVALID_EXPIRES, "Invalid expires") from exc
    if (aware(now) if now is not None else utcnow()) >= expires_dt:
        raise SignedUrlError(SignedUrlErrorCode.EXPIRED, "Signed URL has expired")
    return expires_dt


def verify_signed_url(
    url: str = "",
    *,
    secrets: str | Sequence[str],
    purpose: str,
    method: str = "GET",
    tenant_id: str | None = None,
    allow_permanent: bool = False,
    now: datetime | None = None,
    path: str | None = None,
    query: str | None = None,
) -> SignedUrlVerification:
    """Verify a signed URL's HMAC signature and expiration (URL or ASGI path + raw query)."""
    _require_non_blank(purpose, "Signed URL purpose")
    norm_method = _require_non_blank(method, "HTTP method").strip().upper()
    secret_list = _normalize_secrets(secrets)
    if path is not None:
        canon_path = _canonical_path(path, decode=False)
        all_pairs = parse_qsl(query or "", keep_blank_values=True)
    else:
        parts = urlsplit(url)
        canon_path = _canonical_path(parts.path, decode=True)
        all_pairs = parse_qsl(parts.query, keep_blank_values=True)

    sigs = [v for k, v in all_pairs if k == SIGNATURE_PARAM]
    if not sigs:
        raise SignedUrlError(SignedUrlErrorCode.MISSING_SIGNATURE, "Missing signature parameter")
    if len(sigs) > 1:
        raise SignedUrlError(SignedUrlErrorCode.INVALID_SIGNATURE, "Duplicate signature parameter")
    provided = sigs[0].encode("utf-8")

    signed_pairs = [(k, v) for k, v in all_pairs if k != SIGNATURE_PARAM]
    payload = _canonical_payload(purpose, norm_method, canon_path, tenant_id, signed_pairs)
    matched = -1
    for i, s in enumerate(secret_list):
        if hmac.compare_digest(_compute_signature(s, payload), provided):
            matched = i
            break
    if matched < 0:
        raise SignedUrlError(SignedUrlErrorCode.INVALID_SIGNATURE, "Invalid URL signature")

    expires_dt = _validate_expires(signed_pairs, allow_permanent=allow_permanent, now=now)
    return SignedUrlVerification(
        purpose=purpose,
        method=norm_method,
        path=canon_path,
        tenant_id=tenant_id or None,
        expires_at=expires_dt,
        params=tuple(sorted(signed_pairs, key=lambda pair: pair[0])),
        key_index=matched,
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
