"""Tests for hosting RequiresSignedUrl route verification, rotation, and headers (#1349)."""

from __future__ import annotations

from urllib.parse import urlsplit

import httpx
import pytest
from _signed_urls_helpers import SECRET_1, SECRET_2, make_signed_url_app
from simple_module_core.runtime.signed_urls import sign_temporary_url, sign_url
from simple_module_hosting.auth.signed_urls import build_temporary_signed_url


async def test_valid_temporary_url_and_security_headers() -> None:
    app = make_signed_url_app(tenant_id="tenant-1")
    signed = sign_temporary_url(
        "/api/signed/download?file=report.csv",
        secret=SECRET_1,
        purpose="exports.download",
        tenant_id="tenant-1",
        expires_in=300,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://app.example.com"
    ) as client:
        resp = await client.get(signed)
    assert resp.status_code == 200
    assert resp.json() == {
        "purpose": "exports.download",
        "tenant_id": "tenant-1",
        "key_index": 0,
        "user": None,
        "mode": None,
    }
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert resp.headers["cache-control"] == "private, no-store"


async def test_raw_streaming_error_and_non_ascii_responses_carry_security_headers() -> None:
    app = make_signed_url_app(tenant_id="tenant-1")
    signed_raw = sign_temporary_url(
        "/api/signed/raw-response",
        secret=SECRET_1,
        purpose="exports.raw",
        tenant_id="tenant-1",
        expires_in=300,
    )
    signed_stream = sign_temporary_url(
        "/api/signed/stream",
        secret=SECRET_1,
        purpose="exports.stream",
        tenant_id="tenant-1",
        expires_in=300,
    )
    signed_crash = sign_temporary_url(
        "/api/signed/crash",
        secret=SECRET_1,
        purpose="exports.crash",
        tenant_id="tenant-1",
        expires_in=300,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="https://app.example.com",
    ) as client:
        ok_raw = await client.get(signed_raw)
        ok_stream = await client.get(signed_stream)
        bad_missing = await client.get("/api/signed/raw-response")
        bad_non_ascii = await client.get(
            "/api/signed/raw-response?expires=9999999999&signature=%E2%9C%93"
        )
        err_500 = await client.get(signed_crash, headers={"accept": "application/json"})

    assert ok_raw.status_code == 200
    assert ok_stream.status_code == 200 and ok_stream.text == "hello"
    assert bad_missing.status_code == 403
    assert bad_non_ascii.status_code == 403
    assert err_500.status_code == 500
    for resp in (ok_raw, ok_stream, bad_missing, bad_non_ascii, err_500):
        assert resp.headers["referrer-policy"] == "no-referrer"
        assert resp.headers["cache-control"] == "private, no-store"


async def test_tampered_cross_tenant_permanent_methods_and_key_rotation() -> None:
    app = make_signed_url_app(tenant_id="tenant-1", secrets=(SECRET_1, SECRET_2))
    rotated_url = sign_temporary_url(
        "/api/signed/download",
        secret=SECRET_2,
        purpose="exports.download",
        tenant_id="tenant-1",
        expires_in=300,
    )
    newly_minted = build_temporary_signed_url(
        "/api/signed/download",
        purpose="exports.download",
        expires_in=300,
        app=app,
        tenant_id="tenant-1",
    )
    wrong_tenant_url = sign_temporary_url(
        "/api/signed/download",
        secret=SECRET_1,
        purpose="exports.download",
        tenant_id="tenant-2",
        expires_in=300,
    )
    perm_on_temp_route = sign_url(
        "/api/signed/download",
        secret=SECRET_1,
        purpose="exports.download",
        tenant_id="tenant-1",
    )
    perm_allowed = sign_url(
        "/api/signed/permanent",
        secret=SECRET_1,
        purpose="exports.perm",
        tenant_id="tenant-1",
    )
    unbound_url = sign_temporary_url(
        "/api/signed/unbound",
        secret=SECRET_1,
        purpose="exports.unbound",
        tenant_id=None,
        expires_in=300,
    )
    post_ok = sign_temporary_url(
        "/api/signed/action",
        secret=SECRET_1,
        purpose="exports.action",
        method="POST",
        tenant_id="tenant-1",
        expires_in=300,
    )
    post_wrong_method_sig = sign_temporary_url(
        "/api/signed/action",
        secret=SECRET_1,
        purpose="exports.action",
        method="GET",
        tenant_id="tenant-1",
        expires_in=300,
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://app.example.com"
    ) as client:
        r_new = await client.get(newly_minted)
        r_rot = await client.get(rotated_url)
        r_extra = await client.get(rotated_url + "&extra=1")
        r_tenant = await client.get(wrong_tenant_url)
        r_perm_denied = await client.get(perm_on_temp_route)
        r_perm_ok = await client.get(perm_allowed)
        r_unbound = await client.get(unbound_url)
        r_post_ok = await client.post(post_ok)
        r_post_wrong = await client.post(post_wrong_method_sig)

    assert r_new.status_code == 200 and r_new.json()["key_index"] == 0
    assert r_rot.status_code == 200 and r_rot.json()["key_index"] == 1
    assert r_extra.status_code == 403
    assert r_tenant.status_code == 403
    assert r_perm_denied.status_code == 403
    assert r_perm_ok.status_code == 200
    assert r_unbound.status_code == 200
    assert r_post_ok.status_code == 200
    assert r_post_wrong.status_code == 403

    # Removing the retired key revokes old links immediately.
    revoked_app = make_signed_url_app(tenant_id="tenant-1", secrets=(SECRET_1,))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=revoked_app), base_url="https://app.example.com"
    ) as client:
        assert (await client.get(rotated_url)).status_code == 403


async def test_catchall_path_params_preserve_segments_and_literal_escapes() -> None:
    app = make_signed_url_app(tenant_id="tenant-1")
    signed_ab = sign_temporary_url(
        "/api/signed/files/a/b",
        secret=SECRET_1,
        purpose="files.download",
        tenant_id="tenant-1",
        expires_in=300,
    )
    query_ab = urlsplit(signed_ab).query

    signed_special = sign_temporary_url(
        "/api/signed/files/a%3Fb%23c%252Fd",
        secret=SECRET_1,
        purpose="files.download",
        tenant_id="tenant-1",
        expires_in=300,
    )
    query_special = urlsplit(signed_special).query

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://app.example.com"
    ) as client:
        assert (await client.get(signed_ab)).status_code == 200
        assert (await client.get(f"/api/signed/files/a//b?{query_ab}")).status_code == 403
        # %2e bypasses httpx client-side dot normalization so ASGI receives /a/./b.
        assert (await client.get(f"/api/signed/files/a/%2e/b?{query_ab}")).status_code == 403

        ok_special = await client.get(signed_special)
        assert ok_special.status_code == 200
        assert ok_special.json()["key"] == "a?b#c%2Fd"
        assert (
            await client.get(f"/api/signed/files/a%3Fb%23c/d?{query_special}")
        ).status_code == 403


async def test_previous_secret_keys_preserves_whitespace_and_forbids_placeholder_in_prod(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydantic import ValidationError
    from simple_module_hosting.config.bootstrap_settings import (
        PLACEHOLDER_SECRET_KEY,
        BootstrapSettings,
    )

    padded_secret = "  rotated-secret-with-spaces  "
    monkeypatch.setenv("SM_PREVIOUS_SECRET_KEYS", f'["{padded_secret}"]')
    loaded = BootstrapSettings(_env_file=None, secret_key=SECRET_1)
    assert loaded.previous_secret_keys == (padded_secret,)

    app = make_signed_url_app(
        tenant_id="tenant-1", secrets=(SECRET_1, *loaded.previous_secret_keys)
    )
    old_url = sign_temporary_url(
        "/api/signed/download",
        secret=padded_secret,
        purpose="exports.download",
        tenant_id="tenant-1",
        expires_in=300,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://app.example.com"
    ) as client:
        resp = await client.get(old_url)
    assert resp.status_code == 200 and resp.json()["key_index"] == 1

    monkeypatch.delenv("SM_PREVIOUS_SECRET_KEYS", raising=False)
    prod_ok = BootstrapSettings(
        _env_file=None,
        environment="production",
        secret_key=SECRET_1,
        previous_secret_keys=(SECRET_2,),
    )
    assert prod_ok.previous_secret_keys == (SECRET_2,)

    with pytest.raises(ValidationError, match="placeholder"):
        BootstrapSettings(
            _env_file=None,
            environment="production",
            secret_key=SECRET_1,
            previous_secret_keys=(PLACEHOLDER_SECRET_KEY,),
        )
