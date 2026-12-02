"""Tests for core HMAC signed and temporary signed URLs (#1349)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import pytest
from simple_module_core.runtime import signed_urls as signed_urls_mod
from simple_module_core.runtime.signed_urls import (
    DEFAULT_MAX_TTL,
    SIGNATURE_PARAM,
    SignedUrlError,
    SignedUrlErrorCode,
    sign_temporary_url,
    sign_url,
    verify_signed_url,
)

SECRET_A = "root-secret-alpha-0123456789abcdef"
SECRET_B = "root-secret-bravo-fedcba9876543210"
FIXED_NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)


def test_temporary_signed_url_valid_and_uses_signature_param() -> None:
    url = sign_temporary_url(
        "https://app.example.com/api/exports/42?format=csv",
        secret=SECRET_A,
        purpose="exports.download",
        expires_in=timedelta(minutes=15),
        tenant_id="tenant-1",
        now=FIXED_NOW,
    )
    query = dict(parse_qsl(urlsplit(url).query, keep_blank_values=True))
    assert SIGNATURE_PARAM in query
    assert "expires" in query

    result = verify_signed_url(
        url,
        secrets=SECRET_A,
        purpose="exports.download",
        tenant_id="tenant-1",
        now=FIXED_NOW + timedelta(minutes=14),
    )
    assert result.purpose == "exports.download"
    assert result.method == "GET"
    assert result.path == "/api/exports/42"
    assert result.tenant_id == "tenant-1"
    assert result.expires_at == FIXED_NOW + timedelta(minutes=15)
    assert result.key_index == 0
    assert ("format", "csv") in result.params


def test_permanent_signed_url_requires_allow_permanent() -> None:
    url = sign_url(
        "/api/webhooks/ack",
        secret=SECRET_A,
        purpose="webhooks.ack",
        params={"id": "evt_1"},
    )
    with pytest.raises(SignedUrlError) as exc_info:
        verify_signed_url(url, secrets=SECRET_A, purpose="webhooks.ack")
    assert exc_info.value.code is SignedUrlErrorCode.MISSING_EXPIRES

    result = verify_signed_url(
        url,
        secrets=SECRET_A,
        purpose="webhooks.ack",
        allow_permanent=True,
    )
    assert result.expires_at is None
    assert result.params == (("id", "evt_1"),)


def test_tampered_param_and_appended_unsigned_param_rejected() -> None:
    url = sign_temporary_url(
        "/api/files/7?download=1",
        secret=SECRET_A,
        purpose="files.download",
        expires_in=300,
        now=FIXED_NOW,
    )
    tampered = url.replace("download=1", "download=0")
    with pytest.raises(SignedUrlError) as exc_info:
        verify_signed_url(tampered, secrets=SECRET_A, purpose="files.download", now=FIXED_NOW)
    assert exc_info.value.code is SignedUrlErrorCode.INVALID_SIGNATURE

    for suffix in ("&extra=1", "&extra=", "&extra"):
        with pytest.raises(SignedUrlError) as exc_info:
            verify_signed_url(
                url + suffix, secrets=SECRET_A, purpose="files.download", now=FIXED_NOW
            )
        assert exc_info.value.code is SignedUrlErrorCode.INVALID_SIGNATURE


def test_missing_or_duplicate_signature_rejected() -> None:
    with pytest.raises(SignedUrlError) as exc_info:
        verify_signed_url(
            "/api/files/7?expires=9999999999",
            secrets=SECRET_A,
            purpose="files.download",
            now=FIXED_NOW,
        )
    assert exc_info.value.code is SignedUrlErrorCode.MISSING_SIGNATURE

    url = sign_temporary_url(
        "/api/files/7",
        secret=SECRET_A,
        purpose="files.download",
        expires_in=60,
        now=FIXED_NOW,
    )
    with pytest.raises(SignedUrlError) as exc_info:
        verify_signed_url(
            f"{url}&signature=forged",
            secrets=SECRET_A,
            purpose="files.download",
            now=FIXED_NOW,
        )
    assert exc_info.value.code is SignedUrlErrorCode.INVALID_SIGNATURE


def test_wrong_http_method_rejected_and_case_insensitive() -> None:
    url = sign_temporary_url(
        "/api/invites/accept",
        secret=SECRET_A,
        purpose="invites.accept",
        method="post",
        expires_in=60,
        now=FIXED_NOW,
    )
    result = verify_signed_url(
        url,
        secrets=SECRET_A,
        purpose="invites.accept",
        method="POST",
        now=FIXED_NOW,
    )
    assert result.method == "POST"

    with pytest.raises(SignedUrlError) as exc_info:
        verify_signed_url(
            url,
            secrets=SECRET_A,
            purpose="invites.accept",
            method="GET",
            now=FIXED_NOW,
        )
    assert exc_info.value.code is SignedUrlErrorCode.INVALID_SIGNATURE


def test_expired_link_rejected_using_utcnow(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(signed_urls_mod, "utcnow", lambda: FIXED_NOW)
    url = sign_temporary_url(
        "/api/exports/1",
        secret=SECRET_A,
        purpose="exports.download",
        expires_in=timedelta(seconds=60),
    )

    monkeypatch.setattr(signed_urls_mod, "utcnow", lambda: FIXED_NOW + timedelta(seconds=59))
    verify_signed_url(url, secrets=SECRET_A, purpose="exports.download")

    monkeypatch.setattr(signed_urls_mod, "utcnow", lambda: FIXED_NOW + timedelta(seconds=60))
    with pytest.raises(SignedUrlError) as exc_info:
        verify_signed_url(url, secrets=SECRET_A, purpose="exports.download")
    assert exc_info.value.code is SignedUrlErrorCode.EXPIRED


def test_cross_purpose_and_cross_tenant_replay_rejected() -> None:
    url = sign_temporary_url(
        "/api/items/9",
        secret=SECRET_A,
        purpose="items.export",
        tenant_id="tenant-a",
        expires_in=60,
        now=FIXED_NOW,
    )
    with pytest.raises(SignedUrlError) as exc_info:
        verify_signed_url(
            url,
            secrets=SECRET_A,
            purpose="items.delete",
            tenant_id="tenant-a",
            now=FIXED_NOW,
        )
    assert exc_info.value.code is SignedUrlErrorCode.INVALID_SIGNATURE

    for wrong_tenant in ("tenant-b", None):
        with pytest.raises(SignedUrlError) as exc_info:
            verify_signed_url(
                url,
                secrets=SECRET_A,
                purpose="items.export",
                tenant_id=wrong_tenant,
                now=FIXED_NOW,
            )
        assert exc_info.value.code is SignedUrlErrorCode.INVALID_SIGNATURE


def test_key_rotation_accepts_current_and_previous_secrets() -> None:
    old_url = sign_temporary_url(
        "/api/files/1",
        secret=SECRET_A,
        purpose="files.download",
        expires_in=60,
        now=FIXED_NOW,
    )
    new_url = sign_temporary_url(
        "/api/files/1",
        secret=SECRET_B,
        purpose="files.download",
        expires_in=60,
        now=FIXED_NOW,
    )

    rotated = [SECRET_B, SECRET_A]
    res_new = verify_signed_url(new_url, secrets=rotated, purpose="files.download", now=FIXED_NOW)
    res_old = verify_signed_url(old_url, secrets=rotated, purpose="files.download", now=FIXED_NOW)
    assert res_new.key_index == 0
    assert res_old.key_index == 1

    with pytest.raises(SignedUrlError) as exc_info:
        verify_signed_url(old_url, secrets=[SECRET_B], purpose="files.download", now=FIXED_NOW)
    assert exc_info.value.code is SignedUrlErrorCode.INVALID_SIGNATURE


def test_query_order_independence_and_path_normalization() -> None:
    url = sign_temporary_url(
        "https://app.example.com/api/files/my file.pdf?b=2&a=1",
        secret=SECRET_A,
        purpose="files.download",
        expires_in=60,
        now=FIXED_NOW,
    )
    parts = urlsplit(url)
    reordered = urlencode(list(reversed(parse_qsl(parts.query, keep_blank_values=True))))
    reordered_url = urlunsplit(("", "", "/api/files/my%20file.pdf", reordered, ""))

    res = verify_signed_url(
        reordered_url, secrets=SECRET_A, purpose="files.download", now=FIXED_NOW
    )
    assert res.path == "/api/files/my%20file.pdf"


def test_validation_guards_blank_purpose_ttl_cap_and_reserved_params() -> None:
    with pytest.raises(ValueError, match="purpose"):
        sign_url("/api/x", secret=SECRET_A, purpose="   ")
    with pytest.raises(ValueError, match="purpose"):
        verify_signed_url("/api/x?signature=a", secrets=SECRET_A, purpose="")

    with pytest.raises(ValueError, match="exceeds maximum"):
        sign_temporary_url(
            "/api/x",
            secret=SECRET_A,
            purpose="x.read",
            expires_in=DEFAULT_MAX_TTL + timedelta(seconds=1),
            now=FIXED_NOW,
        )
    with pytest.raises(ValueError, match="positive"):
        sign_temporary_url("/api/x", secret=SECRET_A, purpose="x.read", expires_in=0, now=FIXED_NOW)
    with pytest.raises(ValueError, match="reserved"):
        sign_url("/api/x?signature=abc", secret=SECRET_A, purpose="x.read")
    with pytest.raises(ValueError, match="expires"):
        sign_temporary_url(
            "/api/x?expires=123",
            secret=SECRET_A,
            purpose="x.read",
            expires_in=60,
            now=FIXED_NOW,
        )
