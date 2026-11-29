"""Polling and single-use consumption for device authorization requests."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from simple_module_core.runtime.datetimes import utcnow as _utcnow
from simple_module_db import ALL_TENANTS_OPTION
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from api_tokens.core.constants import (
    DEVICE_MAX_FAILED_ATTEMPTS,
    DEVICE_SLOW_DOWN_INCREMENT_SECONDS,
    DeviceRequestStatus,
)
from api_tokens.credentials.device_crypto import InvalidToken, hash_code, unseal_token
from api_tokens.models import ApiToken, DeviceAuthRequest


@dataclass(frozen=True)
class PollResult:
    """Outcome of polling ``POST /api/api_tokens/device/token``."""

    error: str | None = None
    error_description: str | None = None
    interval: int | None = None
    access_token: str | None = None
    expires_at: datetime | None = None
    tenant_id: str | None = None


def _err(code: str, description: str, interval: int | None = None) -> PollResult:
    return PollResult(error=code, error_description=description, interval=interval)


async def poll_device_request(db: AsyncSession, *, device_code: str, secret_key: str) -> PollResult:
    """Poll for token issuance; enforces single-use consumption across dialects."""
    now = _utcnow()
    stmt = (
        select(DeviceAuthRequest)
        .where(col(DeviceAuthRequest.device_code_hash) == hash_code(device_code))
        .with_for_update()
    )
    req = (await db.execute(stmt)).scalar_one_or_none()
    if req is None or req.expires_at <= now or req.status == DeviceRequestStatus.CONSUMED:
        return _err("expired_token", "The device code has expired or was already used.")
    if req.status == DeviceRequestStatus.DENIED or (
        req.failed_attempts >= DEVICE_MAX_FAILED_ATTEMPTS
    ):
        return _err("access_denied", "The authorization request was denied.")

    if (
        req.status == DeviceRequestStatus.PENDING
        and req.last_polled_at is not None
        and (now - req.last_polled_at).total_seconds() < req.interval_seconds
    ):
        req.interval_seconds += DEVICE_SLOW_DOWN_INCREMENT_SECONDS
        req.last_polled_at = now
        await db.flush()
        return _err(
            "slow_down",
            "Polling too frequently; increase the polling interval.",
            interval=req.interval_seconds,
        )

    if req.status == DeviceRequestStatus.PENDING:
        req.last_polled_at = now
        await db.flush()
        return _err("authorization_pending", "The authorization request is still pending.")

    if req.status == DeviceRequestStatus.APPROVED and req.sealed_token:
        try:
            plaintext = unseal_token(req.sealed_token, secret_key)
        except InvalidToken:
            await db.execute(
                update(DeviceAuthRequest)
                .where(col(DeviceAuthRequest.id) == req.id)
                .values(status=DeviceRequestStatus.CONSUMED, sealed_token=None, updated_at=now)
            )
            await db.commit()
            return _err("expired_token", "The device code is no longer valid.")
        token_expires: datetime | None = None
        if req.token_id is not None:
            tok_stmt = (
                select(ApiToken.expires_at)
                .where(col(ApiToken.id) == req.token_id)
                .execution_options(**{ALL_TENANTS_OPTION: True})
            )
            token_expires = (await db.execute(tok_stmt)).scalar_one_or_none()
        consume = (
            update(DeviceAuthRequest)
            .where(
                col(DeviceAuthRequest.id) == req.id,
                col(DeviceAuthRequest.status) == DeviceRequestStatus.APPROVED,
                col(DeviceAuthRequest.expires_at) > now,
                col(DeviceAuthRequest.sealed_token).is_not(None),
            )
            .values(
                status=DeviceRequestStatus.CONSUMED,
                sealed_token=None,
                last_polled_at=now,
                updated_at=now,
            )
        )
        res = await db.execute(consume)
        if (res.rowcount or 0) != 1:
            return _err("expired_token", "The device code has expired or was already used.")
        await db.commit()
        return PollResult(
            access_token=plaintext,
            expires_at=token_expires,
            tenant_id=req.tenant_id,
        )

    return _err("expired_token", "The device code has expired or was already used.")


__all__ = ["PollResult", "poll_device_request"]
