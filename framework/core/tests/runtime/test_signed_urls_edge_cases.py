"""Edge-case regression tests for core signed URLs (#1349)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode, urlsplit

import pytest
from simple_module_core.runtime.signed_urls import (
    SignedUrlError,
    SignedUrlErrorCode,
    sign_temporary_url,
    sign_url,
    verify_signed_url,
)

SECRET_A = "root-secret-alpha-0123456789abcdef"
FIXED_NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)


def test_non_canonical_segments_do_not_share_signatures() -> None:
    url = sign_temporary_url(
        "/api/files/a/b",
        secret=SECRET_A,
        purpose="files.download",
        expires_in=60,
        now=FIXED_NOW,
    )
    query = urlsplit(url).query
    for variant in ("/api/files/a//b", "/api/files/a/./b", "/api/files/x/../a/b"):
        with pytest.raises(SignedUrlError) as exc_info:
            verify_signed_url(
                f"{variant}?{query}",
                secrets=SECRET_A,
                purpose="files.download",
                now=FIXED_NOW,
            )
        assert exc_info.value.code is SignedUrlErrorCode.INVALID_SIGNATURE


def test_predecoded_path_and_query_do_not_double_decode_or_resplit() -> None:
    url = sign_temporary_url(
        "/api/files/a%3Fb%23c%252Fd",
        secret=SECRET_A,
        purpose="files.download",
        expires_in=60,
        now=FIXED_NOW,
    )
    raw_query = urlsplit(url).query
    res = verify_signed_url(
        secrets=SECRET_A,
        purpose="files.download",
        path="/api/files/a?b#c%2Fd",
        query=raw_query,
        now=FIXED_NOW,
    )
    assert res.path == "/api/files/a?b#c%2Fd"

    with pytest.raises(SignedUrlError) as exc_info:
        verify_signed_url(
            secrets=SECRET_A,
            purpose="files.download",
            path="/api/files/a?b#c/d",
            query=raw_query,
            now=FIXED_NOW,
        )
    assert exc_info.value.code is SignedUrlErrorCode.INVALID_SIGNATURE


def test_repeated_query_key_order_is_preserved_while_distinct_keys_reorder() -> None:
    url = sign_temporary_url(
        "/api/files/1",
        secret=SECRET_A,
        purpose="files.download",
        params=[("k", "first"), ("b", "2"), ("k", "second"), ("a", "1")],
        expires_in=60,
        now=FIXED_NOW,
    )
    query = urlsplit(url).query
    sig = dict(pair.split("=", 1) for pair in query.split("&"))["signature"]
    exp = dict(pair.split("=", 1) for pair in query.split("&"))["expires"]

    reordered_distinct = urlencode(
        [
            ("a", "1"),
            ("k", "first"),
            ("k", "second"),
            ("b", "2"),
            ("expires", exp),
            ("signature", sig),
        ]
    )
    verify_signed_url(
        f"/api/files/1?{reordered_distinct}",
        secrets=SECRET_A,
        purpose="files.download",
        now=FIXED_NOW,
    )

    swapped_repeated = urlencode(
        [
            ("a", "1"),
            ("k", "second"),
            ("k", "first"),
            ("b", "2"),
            ("expires", exp),
            ("signature", sig),
        ]
    )
    with pytest.raises(SignedUrlError) as exc_info:
        verify_signed_url(
            f"/api/files/1?{swapped_repeated}",
            secrets=SECRET_A,
            purpose="files.download",
            now=FIXED_NOW,
        )
    assert exc_info.value.code is SignedUrlErrorCode.INVALID_SIGNATURE


def test_non_ascii_signature_returns_invalid_signature() -> None:
    with pytest.raises(SignedUrlError) as exc_info:
        verify_signed_url(
            "/api/files/1?expires=9999999999&signature=%E2%9C%93",
            secrets=SECRET_A,
            purpose="files.download",
            now=FIXED_NOW,
        )
    assert exc_info.value.code is SignedUrlErrorCode.INVALID_SIGNATURE


def test_fractional_clock_never_exceeds_max_ttl_and_rejects_unrepresentable_ttl() -> None:
    fractional_now = datetime(2026, 6, 1, 12, 0, 0, 600_000, tzinfo=UTC)
    cap = timedelta(seconds=60)
    url = sign_temporary_url(
        "/api/files/1",
        secret=SECRET_A,
        purpose="files.download",
        expires_in=cap,
        max_ttl=cap,
        now=fractional_now,
    )
    verified = verify_signed_url(
        url, secrets=SECRET_A, purpose="files.download", now=fractional_now
    )
    assert verified.expires_at is not None
    assert verified.expires_at <= fractional_now + cap

    with pytest.raises(SignedUrlError) as exc_info:
        verify_signed_url(url, secrets=SECRET_A, purpose="files.download", now=fractional_now + cap)
    assert exc_info.value.code is SignedUrlErrorCode.EXPIRED

    with pytest.raises(ValueError, match="cannot be represented"):
        sign_temporary_url(
            "/api/files/1",
            secret=SECRET_A,
            purpose="files.download",
            expires_in=timedelta(milliseconds=200),
            max_ttl=timedelta(milliseconds=300),
            now=fractional_now,
        )


def test_permanent_sign_url_rejects_reserved_expires_param() -> None:
    with pytest.raises(ValueError, match="reserved"):
        sign_url("/api/x?expires=123", secret=SECRET_A, purpose="x.read")
    with pytest.raises(ValueError, match="reserved"):
        sign_url("/api/x", secret=SECRET_A, purpose="x.read", params={"expires": "123"})


def test_expires_at_boundaries_and_exclusive_args() -> None:
    cap = timedelta(seconds=60)
    url = sign_temporary_url(
        "/api/x",
        secret=SECRET_A,
        purpose="x.read",
        expires_at=FIXED_NOW + cap,
        max_ttl=cap,
        now=FIXED_NOW,
    )
    verified = verify_signed_url(url, secrets=SECRET_A, purpose="x.read", now=FIXED_NOW)
    assert verified.expires_at == FIXED_NOW + cap

    with pytest.raises(ValueError, match="exceeds maximum"):
        sign_temporary_url(
            "/api/x",
            secret=SECRET_A,
            purpose="x.read",
            expires_at=FIXED_NOW + cap + timedelta(seconds=1),
            max_ttl=cap,
            now=FIXED_NOW,
        )
    with pytest.raises(ValueError, match="in the future"):
        sign_temporary_url(
            "/api/x", secret=SECRET_A, purpose="x.read", expires_at=FIXED_NOW, now=FIXED_NOW
        )
    with pytest.raises(ValueError, match="exactly one"):
        sign_temporary_url(
            "/api/x",
            secret=SECRET_A,
            purpose="x.read",
            expires_in=60,
            expires_at=FIXED_NOW + cap,
            now=FIXED_NOW,
        )


def test_pre_epoch_expiration_rejected() -> None:
    for pre_epoch_now in (
        datetime(1969, 12, 31, 23, 59, 0, tzinfo=UTC),
        datetime(1969, 12, 31, 23, 59, 0, 500_000, tzinfo=UTC),
    ):
        with pytest.raises(ValueError, match="Unix epoch"):
            sign_temporary_url(
                "/api/x",
                secret=SECRET_A,
                purpose="x.read",
                expires_in=timedelta(seconds=10),
                now=pre_epoch_now,
            )


def test_dst_aware_clock_uses_elapsed_utc_duration() -> None:
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("America/New_York")
    # 2026-11-01 01:45 EDT (UTC-4) -> 30 elapsed minutes later is 01:15 EST (UTC-5).
    before_fallback = datetime(2026, 11, 1, 1, 45, tzinfo=tz, fold=0)
    cap = timedelta(minutes=30)
    url = sign_temporary_url(
        "/api/x",
        secret=SECRET_A,
        purpose="x.read",
        expires_in=cap,
        max_ttl=cap,
        now=before_fallback,
    )
    expected_expiry = before_fallback.astimezone(UTC) + cap
    verified = verify_signed_url(url, secrets=SECRET_A, purpose="x.read", now=before_fallback)
    assert verified.expires_at == expected_expiry

    # Wall-clock 02:15 EST is 90 elapsed minutes later -> must be rejected as exceeding cap.
    wall_clock_90m_later = datetime(2026, 11, 1, 2, 15, tzinfo=tz, fold=1)
    with pytest.raises(ValueError, match="exceeds maximum"):
        sign_temporary_url(
            "/api/x",
            secret=SECRET_A,
            purpose="x.read",
            expires_at=wall_clock_90m_later,
            max_ttl=cap,
            now=before_fallback,
        )
