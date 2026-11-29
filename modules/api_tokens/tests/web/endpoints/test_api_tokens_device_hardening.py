"""Hardening tests for device flow atomicity, NUL rejection, and rate limits."""

from __future__ import annotations

import uuid

import httpx
import pytest
from _api_tokens_support import CSRF_HEADERS, INERTIA_HEADERS
from api_tokens.core.constants import DEVICE_START_API_PATH, DEVICE_TOKEN_API_PATH
from api_tokens.credentials.device_service import DeviceAuthError, DeviceAuthService
from api_tokens.credentials.service import ApiTokenService
from api_tokens.models import ApiToken, DeviceAuthRequest
from simple_module_db import ALL_TENANTS_OPTION
from sqlalchemy import select

APPROVE_URL = "/api-tokens/device/approve"
DENY_URL = "/api-tokens/device/deny"
DEVICE_VIEW_URL = "/api-tokens/device"


async def _anon_client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"client_name": "sm\x00dev", "hostname": "box"},
        {"client_name": "smdev", "hostname": "box\x001"},
        {"client_name": "smdev", "hostname": "box", "tenant": "acme\x00"},
    ],
)
async def test_device_start_rejects_nul_bytes(app, payload):
    async with await _anon_client(app) as client:
        resp = await client.post(DEVICE_START_API_PATH, json=payload)
    assert resp.status_code == 422


async def test_atomic_approval_rejects_race_without_orphaned_pat(app, actor):
    async with await _anon_client(app) as client:
        started = (
            await client.post(
                DEVICE_START_API_PATH, json={"client_name": "smdev", "hostname": "box"}
            )
        ).json()

    async with actor(admin=True) as a:
        page = await a.client.get(
            DEVICE_VIEW_URL, params={"code": started["user_code"]}, headers=INERTIA_HEADERS
        )
        req_id = uuid.UUID(page.json()["props"]["request_info"]["id"])

        # First approval wins.
        first = await a.client.post(
            APPROVE_URL,
            json={
                "user_code": started["user_code"],
                "request_id": str(req_id),
                "tenant_id": a.tenant_id,
                "scopes": ["api_tokens.use"],
                "expires_in_days": 30,
            },
            headers={**CSRF_HEADERS, **INERTIA_HEADERS},
        )
        assert first.status_code == 200

        # Simulated concurrent approval holding a stale pending snapshot fails with 409
        # and rolls back its minted PAT so only one PAT exists.
        async with app.state.sm.db.session_factory() as db:
            stale_req = await db.get(DeviceAuthRequest, req_id)
            assert stale_req is not None
            with pytest.raises(DeviceAuthError) as exc_info:
                await DeviceAuthService(db).approve(
                    req=stale_req,
                    owner_user_id=uuid.UUID(a.user_id),
                    tenant_id=a.tenant_id,
                    scopes=["api_tokens.use"],
                    expires_in_days=30,
                    max_lifetime_days=365,
                    secret_key=app.state.sm.settings.secret_key,
                    token_service=ApiTokenService(db),
                )
            assert exc_info.value.status_code == 409
            await db.rollback()

        async with app.state.sm.db.session_factory() as db:
            tokens = list(
                (
                    await db.execute(
                        select(ApiToken)
                        .where(ApiToken.owner_user_id == uuid.UUID(a.user_id))
                        .execution_options(**{ALL_TENANTS_OPTION: True})
                    )
                ).scalars()
            )
            assert len(tokens) == 1


async def test_device_start_rate_limit_returns_429(app):
    async with await _anon_client(app) as client:
        statuses = []
        for _ in range(12):
            resp = await client.post(
                DEVICE_START_API_PATH, json={"client_name": "smdev", "hostname": "box"}
            )
            statuses.append(resp.status_code)
    assert 429 in statuses


async def test_device_view_lookup_rate_limit_returns_429(app, actor):
    async with actor() as u:
        statuses = []
        for _ in range(32):
            resp = await u.client.get(
                DEVICE_VIEW_URL, params={"code": "AAAA-BBBB"}, headers=INERTIA_HEADERS
            )
            statuses.append(resp.status_code)
    assert 429 in statuses


async def test_device_token_replay_returns_expired_token(app, actor):
    async with await _anon_client(app) as client:
        started = (
            await client.post(
                DEVICE_START_API_PATH, json={"client_name": "smdev", "hostname": "box"}
            )
        ).json()
    async with actor() as u:
        approved = await u.client.post(
            APPROVE_URL,
            json={
                "user_code": started["user_code"],
                "tenant_id": u.tenant_id,
                "scopes": ["api_tokens.use"],
                "expires_in_days": 30,
            },
            headers={**CSRF_HEADERS, **INERTIA_HEADERS},
        )
        assert approved.status_code == 200
    async with await _anon_client(app) as client:
        first = await client.post(
            DEVICE_TOKEN_API_PATH, json={"device_code": started["device_code"]}
        )
        second = await client.post(
            DEVICE_TOKEN_API_PATH, json={"device_code": started["device_code"]}
        )
    assert first.status_code == 200
    assert second.status_code == 400
    assert second.json()["error"] == "expired_token"
