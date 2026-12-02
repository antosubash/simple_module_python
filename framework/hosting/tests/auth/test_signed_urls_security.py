"""Tests for signed-URL token_guard, SM031, OpenAPI, origins, and log scrubbing (#1349)."""

from __future__ import annotations

import logging
from urllib.parse import urlencode, urlsplit

import httpx
import pytest
from _signed_urls_helpers import SECRET_1, Principal, make_signed_url_app
from fastapi import Depends
from simple_module_core.runtime.signed_urls import sign_temporary_url
from simple_module_hosting.auth.permissions import RequiresPermission
from simple_module_hosting.auth.signed_urls import (
    RequiresSignedUrl,
    build_signed_url,
    build_temporary_signed_url,
)
from simple_module_hosting.auth.token_guard import (
    GATE_SIGNED_URL,
    TokenAllowed,
    dependant_gate_kinds,
    route_admits_tokens,
)
from simple_module_hosting.boot._openapi import (
    BEARER_SCHEME,
    SESSION_SCHEME,
    SIGNED_URL_SCHEME,
)
from simple_module_hosting.observability.sentry_scrub_text import REDACTED, scrub_text
from simple_module_hosting.pipeline._route_access import check_unguarded_api_routes


async def test_ambient_api_token_demoted_on_public_and_refused_on_non_public() -> None:
    token = Principal(id="tok-user", roles=["admin"], scopes=["*"])
    idp_bearer = Principal(id="idp-user", roles=["user"], scopes=None)
    signed = sign_temporary_url(
        "/api/signed/download",
        secret=SECRET_1,
        purpose="exports.download",
        tenant_id="tenant-1",
        expires_in=300,
    )

    public_app = make_signed_url_app(principal=token, public=True, tenant_id="tenant-1")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=public_app), base_url="https://app.example.com"
    ) as client:
        resp = await client.get(signed)
    assert resp.status_code == 200
    assert resp.json()["user"] is None

    private_app = make_signed_url_app(principal=token, public=False, tenant_id="tenant-1")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=private_app), base_url="https://app.example.com"
    ) as client:
        resp_private = await client.get(signed)
    assert resp_private.status_code == 403
    assert resp_private.headers["referrer-policy"] == "no-referrer"
    assert resp_private.headers["cache-control"] == "private, no-store"

    # Unscoped IdP bearer principal is still allowed on a private signed route.
    private_idp_app = make_signed_url_app(principal=idp_bearer, public=False, tenant_id="tenant-1")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=private_idp_app), base_url="https://app.example.com"
    ) as client:
        resp_idp = await client.get(signed)
    assert resp_idp.status_code == 200
    assert resp_idp.json()["user"] == "idp-user"


def test_sm031_openapi_and_token_gate_metadata() -> None:
    app = make_signed_url_app(public=True)
    app.add_api_route(
        "/api/private/signed",
        lambda: {"ok": True},
        methods=["GET"],
        dependencies=[
            Depends(RequiresSignedUrl("private.read")),
            Depends(TokenAllowed()),
            Depends(RequiresPermission("x.read")),
        ],
    )
    assert check_unguarded_api_routes(app) == []

    private_route = next(r for r in app.routes if getattr(r, "path", "") == "/api/private/signed")
    assert GATE_SIGNED_URL in dependant_gate_kinds(private_route.dependant)
    assert route_admits_tokens(private_route) is False

    schema = app.openapi()
    assert schema["components"]["securitySchemes"][SIGNED_URL_SCHEME] == {
        "type": "apiKey",
        "in": "query",
        "name": "signature",
    }
    pub_op = schema["paths"]["/api/signed/download"]["get"]
    assert pub_op["x-sm-token"] is False
    assert pub_op["security"] == [{SIGNED_URL_SCHEME: []}]

    priv_op = schema["paths"]["/api/private/signed"]["get"]
    assert priv_op["x-sm-token"] is False
    assert priv_op["security"] == [
        {BEARER_SCHEME: [], SIGNED_URL_SCHEME: []},
        {SESSION_SCHEME: [], SIGNED_URL_SCHEME: []},
    ]


async def test_origin_helpers_never_trust_raw_host_or_offsite_relative_paths() -> None:
    app_bare = make_signed_url_app(public_base_url="", forwarded_host_allowlist=[])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_bare), base_url="https://evil.example.net"
    ) as client:
        r_bare = await client.get(
            "/api/signed/mint-url",
            headers={"X-Forwarded-Host": "attacker.invalid"},
        )
    assert r_bare.json()["url"].startswith("/api/signed/download?")

    app_pub = make_signed_url_app(public_base_url="https://portal.example.org")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_pub), base_url="https://evil.example.net"
    ) as client:
        r_pub = await client.get("/api/signed/mint-url")
    assert r_pub.json()["url"].startswith("https://portal.example.org/api/signed/download?")

    app_allow = make_signed_url_app(forwarded_host_allowlist=["trusted.example.org"])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_allow), base_url="https://trusted.example.org"
    ) as client:
        r_allow = await client.get("/api/signed/mint-url")
    assert r_allow.json()["url"].startswith("https://trusted.example.org/api/signed/download?")

    with pytest.raises(ValueError, match="relative path"):
        build_signed_url("https://evil.example/api/x", purpose="x.read", app=app_pub)
    for bad_path in ("////evil.example/x", "/\\evil.example/x", "\\evil.example/x"):
        with pytest.raises(ValueError, match="safe same-site relative path"):
            build_temporary_signed_url(bad_path, purpose="x.read", expires_in=60, app=app_bare)


async def test_reversing_repeated_query_values_rejected_for_scalar_param() -> None:
    app = make_signed_url_app(tenant_id="tenant-1")
    signed = sign_temporary_url(
        "/api/signed/download",
        secret=SECRET_1,
        purpose="exports.download",
        tenant_id="tenant-1",
        params=[("mode", "safe"), ("mode", "admin")],
        expires_in=300,
    )
    query = urlsplit(signed).query
    pairs = dict(pair.split("=", 1) for pair in query.split("&"))
    swapped = urlencode(
        [
            ("mode", "admin"),
            ("mode", "safe"),
            ("expires", pairs["expires"]),
            ("signature", pairs["signature"]),
        ]
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://app.example.com"
    ) as client:
        assert (await client.get(signed)).status_code == 200
        assert (await client.get(f"/api/signed/download?{swapped}")).status_code == 403


async def test_request_logging_omits_query_string_and_sentry_scrubs_signature(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = make_signed_url_app(tenant_id="tenant-1")
    signed = sign_temporary_url(
        "/api/signed/download",
        secret=SECRET_1,
        purpose="exports.download",
        tenant_id="tenant-1",
        expires_in=300,
    )
    sig_value = signed.split("signature=")[1]

    with caplog.at_level(logging.DEBUG, logger="simple_module.request"):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://app.example.com"
        ) as client:
            resp = await client.get(signed)
    assert resp.status_code == 200
    assert caplog.records
    for record in caplog.records:
        assert sig_value not in str(record.getMessage())
        assert sig_value not in str(getattr(record, "path", ""))
        assert "?" not in str(getattr(record, "path", ""))

    scrubbed = scrub_text(f"GET https://app.example.com{signed}")
    assert sig_value not in scrubbed
    assert f"signature={REDACTED}" in scrubbed


async def test_earlier_dependency_failure_still_gets_signed_url_headers() -> None:
    from fastapi import HTTPException

    async def deny() -> None:
        raise HTTPException(status_code=403, detail="denied earlier")

    app = make_signed_url_app(public=True, tenant_id="tenant-1")
    app.add_api_route(
        "/api/signed/denied",
        lambda: {"ok": True},
        methods=["GET"],
        dependencies=[Depends(deny), Depends(RequiresSignedUrl("exports.denied"))],
    )
    signed = sign_temporary_url(
        "/api/signed/denied",
        secret=SECRET_1,
        purpose="exports.denied",
        tenant_id="tenant-1",
        expires_in=300,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://app.example.com"
    ) as client:
        resp = await client.get(signed)
    assert resp.status_code == 403
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert resp.headers["cache-control"] == "private, no-store"


async def test_root_path_prefix_preserved_in_builder_and_verification() -> None:
    app = make_signed_url_app(public=True, tenant_id="tenant-1")
    transport = httpx.ASGITransport(app=app, root_path="/portal")
    async with httpx.AsyncClient(transport=transport, base_url="https://app.example.com") as client:
        mint = await client.get("/portal/api/signed/mint-url")
        assert mint.status_code == 200
        minted = mint.json()["url"]
        assert minted.startswith("/portal/api/signed/download?")
        resp = await client.get(minted)
    assert resp.status_code == 200

    # Proxy-stripped mode: app.root_path="/portal" while forwarded scope["path"] omits it.
    app_stripped = make_signed_url_app(public=True, tenant_id="tenant-1")
    app_stripped.root_path = "/portal"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_stripped), base_url="https://app.example.com"
    ) as client:
        mint2 = await client.get("/api/signed/mint-url")
        assert mint2.status_code == 200
        minted2 = mint2.json()["url"]
        assert minted2.startswith("/portal/api/signed/download?")
        downstream = minted2.removeprefix("/portal")
        assert (await client.get(downstream)).status_code == 200

    # Query-bearing path equal to root_path must not double the prefix.
    from starlette.requests import Request as StarletteRequest

    fake_req = StarletteRequest(
        {
            "type": "http",
            "method": "GET",
            "path": "/portal",
            "root_path": "/portal",
            "headers": [],
            "app": app,
        }
    )
    built = build_temporary_signed_url(
        "/portal?download=1", purpose="x.read", expires_in=60, request=fake_req
    )
    assert urlsplit(built).path == "/portal"


def test_malformed_previous_secret_keys_error_omits_secret_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydantic import ValidationError
    from simple_module_hosting.config.bootstrap_settings import BootstrapSettings

    leaked = "retired-secret-do-not-log-99999"
    monkeypatch.setenv("SM_PREVIOUS_SECRET_KEYS", f'["{leaked}"')
    with pytest.raises(ValidationError) as exc_info:
        BootstrapSettings(_env_file=None, secret_key=SECRET_1)
    assert leaked not in str(exc_info.value)
