"""Tests for RFC 8628 device authorization flow (GH #1179)."""

from __future__ import annotations

import uuid
from datetime import timedelta

import httpx
from _api_tokens_support import (
    CSRF_HEADERS,
    INERTIA_HEADERS,
    create_pat,
    join_tenant,
)
from api_tokens.core.constants import (
    DEVICE_MAX_FAILED_ATTEMPTS,
    DEVICE_START_API_PATH,
    DEVICE_TOKEN_API_PATH,
    DeviceRequestStatus,
)
from api_tokens.credentials.device_crypto import USER_CODE_ALPHABET
from api_tokens.models import ApiToken, DeviceAuthRequest
from audit_log.models import AuditEntry
from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import ALL_TENANTS_OPTION
from sqlalchemy import select, update

APPROVE_URL = "/api-tokens/device/approve"
DENY_URL = "/api-tokens/device/deny"
DEVICE_VIEW_URL = "/api-tokens/device"


async def _anon_client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )


async def _start(
    app, *, client_name: str = "smdev", hostname: str = "laptop", tenant: str | None = None
) -> dict:
    payload: dict[str, object] = {"client_name": client_name, "hostname": hostname}
    if tenant is not None:
        payload["tenant"] = tenant
    async with await _anon_client(app) as client:
        resp = await client.post(DEVICE_START_API_PATH, json=payload)
    assert resp.status_code == 200, resp.text
    assert "no-store" in resp.headers.get("cache-control", "")
    return resp.json()


async def _poll(app, device_code: str) -> httpx.Response:
    async with await _anon_client(app) as client:
        return await client.post(DEVICE_TOKEN_API_PATH, json={"device_code": device_code})


async def _load_request(app, request_id: str) -> DeviceAuthRequest | None:
    async with app.state.sm.db.session_factory() as session:
        return await session.get(DeviceAuthRequest, uuid.UUID(request_id))


async def test_device_happy_path_single_use_and_sealed_at_rest(app, actor, bearer):
    started = await _start(app, client_name="smdev", hostname="workstation-1")
    user_code = started["user_code"]
    device_code = started["device_code"]
    assert len(user_code) == 9 and user_code[4] == "-"
    assert all(ch in USER_CODE_ALPHABET for ch in user_code.replace("-", ""))
    assert started["verification_uri"] == "http://testserver/api-tokens/device"
    assert started["expires_in"] == 600
    assert started["interval"] == 5

    # Pending poll returns authorization_pending; immediate second poll returns slow_down.
    first_poll = await _poll(app, device_code)
    assert first_poll.status_code == 400
    assert first_poll.json()["error"] == "authorization_pending"

    fast_poll = await _poll(app, device_code)
    assert fast_poll.status_code == 400
    assert fast_poll.json()["error"] == "slow_down"
    assert fast_poll.json()["interval"] == 10

    # Browser session opens /api-tokens/device?code=... and approves.
    async with actor(admin=True) as a:
        page = await a.client.get(
            DEVICE_VIEW_URL, params={"code": user_code}, headers=INERTIA_HEADERS
        )
        assert page.status_code == 200, page.text
        props = page.json()["props"]
        assert props["request_info"]["client_name"] == "smdev"
        assert props["request_info"]["hostname"] == "workstation-1"
        req_id = props["request_info"]["id"]

        # Codes are hashed in DB, never plaintext.
        row = await _load_request(app, req_id)
        assert row is not None
        assert row.device_code_hash != device_code
        assert row.user_code_hash != user_code

        approved = await a.client.post(
            APPROVE_URL,
            json={
                "user_code": user_code,
                "request_id": req_id,
                "tenant_id": a.tenant_id,
                "scopes": ["api_tokens.use", "feature_flags.view"],
                "expires_in_days": 90,
            },
            headers={**CSRF_HEADERS, **INERTIA_HEADERS},
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["props"]["outcome"] == "approved"

        # Token is sealed (not plaintext) while awaiting poll, and token_id is recorded.
        approved_row = await _load_request(app, req_id)
        assert approved_row is not None
        assert approved_row.status == DeviceRequestStatus.APPROVED
        assert approved_row.token_id is not None
        assert approved_row.sealed_token is not None
        assert not approved_row.sealed_token.startswith("smpat_")

    # Poll delivers token ONCE and clears sealed_token.
    issued = await _poll(app, device_code)
    assert issued.status_code == 200, issued.text
    body = issued.json()
    pat = body["access_token"]
    assert pat.startswith("smpat_")
    assert body["token_type"] == "bearer"
    assert body["tenant_id"] == a.tenant_id
    assert body["tenant_slug"] is not None

    consumed_row = await _load_request(app, req_id)
    assert consumed_row is not None
    assert consumed_row.status == DeviceRequestStatus.CONSUMED
    assert consumed_row.sealed_token is None

    # Token is named "<client> on <hostname>" and works on /api/_meta/whoami.
    async with app.state.sm.db.session_factory() as session:
        tok = (
            await session.execute(
                select(ApiToken)
                .where(ApiToken.id == consumed_row.token_id)
                .execution_options(**{ALL_TENANTS_OPTION: True})
            )
        ).scalar_one()
        assert tok.name == "smdev on workstation-1"

    who = await bearer("GET", "/api/_meta/whoami", pat)
    assert who.status_code == 200, who.text
    assert who.json()["tenant_id"] == a.tenant_id

    # Second poll after consumption fails (single use).
    replay = await _poll(app, device_code)
    assert replay.status_code == 400
    assert replay.json()["error"] == "expired_token"

    # Audit entries recorded for start (create), approve (update), and issue (update),
    # without leaking hashes or sealed tokens.
    async with app.state.sm.db.session_factory() as session:
        entries = list(
            (
                await session.execute(
                    select(AuditEntry)
                    .where(
                        AuditEntry.entity_type == "DeviceAuthRequest",
                        AuditEntry.entity_id == req_id,
                    )
                    .execution_options(**{ALL_TENANTS_OPTION: True})
                )
            ).scalars()
        )
        assert len(entries) >= 3
        serialized = str([e.changes for e in entries])
        assert pat not in serialized
        assert device_code not in serialized


async def test_device_deny_and_audit(app, actor):
    started = await _start(app)
    async with actor() as u:
        page = await u.client.get(
            DEVICE_VIEW_URL, params={"code": started["user_code"]}, headers=INERTIA_HEADERS
        )
        req_id = page.json()["props"]["request_info"]["id"]
        denied = await u.client.post(
            DENY_URL,
            json={"user_code": started["user_code"], "request_id": req_id},
            headers={**CSRF_HEADERS, **INERTIA_HEADERS},
        )
        assert denied.status_code == 200
        assert denied.json()["props"]["outcome"] == "denied"

    poll = await _poll(app, started["device_code"])
    assert poll.status_code == 400
    assert poll.json()["error"] == "access_denied"


async def test_device_approval_enforces_session_only_and_csrf(app, actor, bearer):
    started = await _start(app)
    async with actor(admin=True) as a:
        pat = (await create_pat(a.client, ["api_tokens.use"]))["token"]
        payload = {
            "user_code": started["user_code"],
            "tenant_id": a.tenant_id,
            "scopes": ["api_tokens.use"],
            "expires_in_days": 30,
        }
        # Token cannot open approval page or approve/deny.
        assert (
            await bearer("GET", DEVICE_VIEW_URL, pat, headers=INERTIA_HEADERS)
        ).status_code == 403
        assert (await bearer("POST", APPROVE_URL, pat, json=payload)).status_code == 403
        assert (
            await bearer("POST", DENY_URL, pat, json={"user_code": started["user_code"]})
        ).status_code == 403

        # Cookie session without CSRF token is refused on approve & deny.
        assert (await a.client.post(APPROVE_URL, json=payload)).status_code == 403
        assert (
            await a.client.post(DENY_URL, json={"user_code": started["user_code"]})
        ).status_code == 403


async def test_device_bad_code_lockout(app, actor):
    started = await _start(app)
    async with actor() as u:
        page = await u.client.get(
            DEVICE_VIEW_URL, params={"code": started["user_code"]}, headers=INERTIA_HEADERS
        )
        req_id = page.json()["props"]["request_info"]["id"]

        for attempt in range(DEVICE_MAX_FAILED_ATTEMPTS):
            resp = await u.client.post(
                APPROVE_URL,
                json={
                    "user_code": "AAAA-AAAA",
                    "request_id": req_id,
                    "tenant_id": u.tenant_id,
                    "scopes": ["api_tokens.use"],
                    "expires_in_days": 30,
                },
                headers=CSRF_HEADERS,
            )
            expected = 423 if attempt == DEVICE_MAX_FAILED_ATTEMPTS - 1 else 400
            assert resp.status_code == expected

    # Even with the right code, request is now locked and poll reports access_denied.
    poll = await _poll(app, started["device_code"])
    assert poll.status_code == 400
    assert poll.json()["error"] == "access_denied"


async def test_device_expired_poll_and_purge(app, actor):
    started = await _start(app)
    async with actor() as u:
        page = await u.client.get(
            DEVICE_VIEW_URL, params={"code": started["user_code"]}, headers=INERTIA_HEADERS
        )
        req_id = page.json()["props"]["request_info"]["id"]

    async with app.state.sm.db.session_factory() as session:
        await session.execute(
            update(DeviceAuthRequest)
            .where(DeviceAuthRequest.id == uuid.UUID(req_id))
            .values(expires_at=utcnow() - timedelta(seconds=10))
        )
        await session.commit()

    poll = await _poll(app, started["device_code"])
    assert poll.status_code == 400
    assert poll.json()["error"] == "expired_token"

    # A subsequent /device/start purges the expired row.
    await _start(app)
    assert await _load_request(app, req_id) is None


async def test_device_tenant_hint_preselects_and_rejects_foreign_tenant(app, actor):
    async with actor() as u:
        second_tenant = await join_tenant(app, u.user_id, "second@example.com")
        started = await _start(app, tenant=second_tenant)
        page = await u.client.get(
            DEVICE_VIEW_URL, params={"code": started["user_code"]}, headers=INERTIA_HEADERS
        )
        props = page.json()["props"]
        assert props["selected_tenant_id"] == second_tenant

        # Foreign tenant is refused (403).
        bad = await u.client.post(
            APPROVE_URL,
            json={
                "user_code": started["user_code"],
                "tenant_id": "nonexistent-tenant-id",
                "scopes": ["api_tokens.use"],
                "expires_in_days": 30,
            },
            headers=CSRF_HEADERS,
        )
        assert bad.status_code == 403
