"""RFC 8628 device authorization request lifecycle."""

from __future__ import annotations

import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta

from simple_module_core.runtime.datetimes import utcnow as _utcnow
from simple_module_db import ALL_TENANTS_OPTION, tenant_context
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from api_tokens.core.constants import (
    DEVICE_CODE_EXPIRES_SECONDS,
    DEVICE_MAX_FAILED_ATTEMPTS,
    DEVICE_POLL_INTERVAL_SECONDS,
    DEVICE_SLOW_DOWN_INCREMENT_SECONDS,
    NAME_MAX_LENGTH,
    DeviceRequestStatus,
    TokenKind,
)
from api_tokens.credentials.device_crypto import (
    InvalidToken,
    generate_device_code,
    generate_user_code,
    hash_code,
    normalize_user_code,
    seal_token,
    unseal_token,
)
from api_tokens.credentials.service import ApiTokenService
from api_tokens.models import ApiToken, DeviceAuthRequest

_PURGE_BATCH_LIMIT = 100
_MAX_CODE_GENERATION_RETRIES = 5


class DeviceAuthError(Exception):
    """A browser-side device approval error carrying a locale key and HTTP status."""

    def __init__(self, key: str, status_code: int = 400) -> None:
        super().__init__(key)
        self.key = key
        self.status_code = status_code


@dataclass(frozen=True)
class PollResult:
    """Outcome of polling ``POST /api/api_tokens/device/token``."""

    error: str | None = None
    error_description: str | None = None
    interval: int | None = None
    access_token: str | None = None
    expires_at: datetime | None = None
    tenant_id: str | None = None


class DeviceAuthService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def purge_expired(self) -> int:
        """Delete expired device requests so stale codes do not linger."""
        now = _utcnow()
        stmt = (
            select(DeviceAuthRequest)
            .where(col(DeviceAuthRequest.expires_at) <= now)
            .limit(_PURGE_BATCH_LIMIT)
        )
        rows = list((await self.db.execute(stmt)).scalars())
        for row in rows:
            await self.db.delete(row)
        if rows:
            await self.db.flush()
        return len(rows)

    async def start(
        self,
        *,
        client_name: str,
        hostname: str,
        tenant_hint: str | None = None,
    ) -> tuple[DeviceAuthRequest, str, str]:
        """Create a new pending device request; return ``(row, device_code, user_code)``."""
        await self.purge_expired()
        now = _utcnow()
        expires_at = now + timedelta(seconds=DEVICE_CODE_EXPIRES_SECONDS)
        for _ in range(_MAX_CODE_GENERATION_RETRIES):
            device_code = generate_device_code()
            user_code = generate_user_code()
            normalized = normalize_user_code(user_code)
            assert normalized is not None
            row = DeviceAuthRequest(
                device_code_hash=hash_code(device_code),
                user_code_hash=hash_code(normalized),
                client_name=client_name,
                hostname=hostname,
                tenant_hint=tenant_hint,
                status=DeviceRequestStatus.PENDING,
                interval_seconds=DEVICE_POLL_INTERVAL_SECONDS,
                expires_at=expires_at,
            )
            try:
                async with self.db.begin_nested():
                    self.db.add(row)
                    await self.db.flush()
                return row, device_code, user_code
            except IntegrityError:
                continue
        raise RuntimeError("failed to generate a unique device authorization code")

    async def lookup_by_user_code(
        self, raw_user_code: str
    ) -> tuple[DeviceAuthRequest | None, str | None]:
        """Find a pending, unexpired, unlocked request for *raw_user_code*."""
        normalized = normalize_user_code(raw_user_code)
        if normalized is None:
            return None, "api_tokens.device.errors.invalid_code"
        stmt = select(DeviceAuthRequest).where(
            col(DeviceAuthRequest.user_code_hash) == hash_code(normalized)
        )
        req = (await self.db.execute(stmt)).scalar_one_or_none()
        if req is None:
            return None, "api_tokens.device.errors.invalid_code"
        if req.expires_at <= _utcnow():
            return None, "api_tokens.device.errors.expired"
        if req.failed_attempts >= DEVICE_MAX_FAILED_ATTEMPTS:
            return None, "api_tokens.device.errors.locked"
        if req.status != DeviceRequestStatus.PENDING:
            return None, "api_tokens.device.errors.already_handled"
        return req, None

    async def resolve_for_submission(
        self, *, user_code: str, request_id: uuid.UUID | None = None
    ) -> DeviceAuthRequest:
        """Validate a browser approve/deny submission, tracking bad-code lockouts."""
        normalized = normalize_user_code(user_code)
        if request_id is not None:
            req = await self.db.get(DeviceAuthRequest, request_id)
            if req is None:
                raise DeviceAuthError("api_tokens.device.errors.invalid_code", status_code=404)
            if req.expires_at <= _utcnow():
                raise DeviceAuthError("api_tokens.device.errors.expired", status_code=410)
            if req.failed_attempts >= DEVICE_MAX_FAILED_ATTEMPTS:
                raise DeviceAuthError("api_tokens.device.errors.locked", status_code=423)
            if req.status != DeviceRequestStatus.PENDING:
                raise DeviceAuthError("api_tokens.device.errors.already_handled", status_code=409)
            if normalized is None or hash_code(normalized) != req.user_code_hash:
                req.failed_attempts += 1
                if req.failed_attempts >= DEVICE_MAX_FAILED_ATTEMPTS:
                    req.status = DeviceRequestStatus.DENIED
                    req.sealed_token = None
                await self.db.commit()
                if req.failed_attempts >= DEVICE_MAX_FAILED_ATTEMPTS:
                    raise DeviceAuthError("api_tokens.device.errors.locked", status_code=423)
                raise DeviceAuthError("api_tokens.device.errors.invalid_code", status_code=400)
            return req

        req, err = await self.lookup_by_user_code(user_code)
        if req is None:
            status = 410 if err == "api_tokens.device.errors.expired" else 400
            if err == "api_tokens.device.errors.locked":
                status = 423
            elif err == "api_tokens.device.errors.already_handled":
                status = 409
            raise DeviceAuthError(
                err or "api_tokens.device.errors.invalid_code", status_code=status
            )
        return req

    async def approve(
        self,
        *,
        req: DeviceAuthRequest,
        owner_user_id: uuid.UUID,
        tenant_id: str | None,
        scopes: list[str],
        expires_in_days: int,
        max_lifetime_days: int,
        secret_key: str,
        token_service: ApiTokenService,
    ) -> tuple[DeviceAuthRequest, ApiToken]:
        """Mint a PAT for *req*, seal it at rest, and mark the request approved."""
        token_name = f"{req.client_name} on {req.hostname}"[:NAME_MAX_LENGTH]
        ctx = tenant_context(tenant_id) if tenant_id is not None else nullcontext()
        with ctx:
            token, plaintext = await token_service.create(
                kind=TokenKind.PERSONAL,
                name=token_name,
                scopes=scopes,
                expires_in_days=expires_in_days,
                max_lifetime_days=max_lifetime_days,
                owner_user_id=owner_user_id,
            )
        req.status = DeviceRequestStatus.APPROVED
        req.user_id = owner_user_id
        req.tenant_id = token.tenant_id
        req.token_id = token.id
        req.sealed_token = seal_token(plaintext, secret_key)
        await self.db.flush()
        return req, token

    async def deny(self, *, req: DeviceAuthRequest, user_id: uuid.UUID) -> DeviceAuthRequest:
        """Mark a pending device request denied."""
        req.status = DeviceRequestStatus.DENIED
        req.user_id = user_id
        req.sealed_token = None
        await self.db.flush()
        return req

    async def poll(self, *, device_code: str, secret_key: str) -> PollResult:
        """Poll for token issuance (RFC 8628 § 3.5); delivers the token at most once."""
        now = _utcnow()
        stmt = (
            select(DeviceAuthRequest)
            .where(col(DeviceAuthRequest.device_code_hash) == hash_code(device_code))
            .with_for_update()
        )
        req = (await self.db.execute(stmt)).scalar_one_or_none()
        if req is None or req.expires_at <= now or req.status == DeviceRequestStatus.CONSUMED:
            return PollResult(
                error="expired_token",
                error_description="The device code has expired or was already used.",
            )
        if req.status == DeviceRequestStatus.DENIED or (
            req.failed_attempts >= DEVICE_MAX_FAILED_ATTEMPTS
        ):
            return PollResult(
                error="access_denied",
                error_description="The authorization request was denied.",
            )

        if (
            req.status == DeviceRequestStatus.PENDING
            and req.last_polled_at is not None
            and (now - req.last_polled_at).total_seconds() < req.interval_seconds
        ):
            req.interval_seconds += DEVICE_SLOW_DOWN_INCREMENT_SECONDS
            req.last_polled_at = now
            await self.db.flush()
            return PollResult(
                error="slow_down",
                error_description="Polling too frequently; increase the polling interval.",
                interval=req.interval_seconds,
            )

        if req.status == DeviceRequestStatus.PENDING:
            req.last_polled_at = now
            await self.db.flush()
            return PollResult(
                error="authorization_pending",
                error_description="The authorization request is still pending.",
            )

        if req.status == DeviceRequestStatus.APPROVED and req.sealed_token:
            try:
                plaintext = unseal_token(req.sealed_token, secret_key)
            except InvalidToken:
                req.status = DeviceRequestStatus.CONSUMED
                req.sealed_token = None
                await self.db.flush()
                return PollResult(
                    error="expired_token",
                    error_description="The device code is no longer valid.",
                )
            token_expires: datetime | None = None
            if req.token_id is not None:
                tok_stmt = (
                    select(ApiToken.expires_at)
                    .where(col(ApiToken.id) == req.token_id)
                    .execution_options(**{ALL_TENANTS_OPTION: True})
                )
                token_expires = (await self.db.execute(tok_stmt)).scalar_one_or_none()
            req.status = DeviceRequestStatus.CONSUMED
            req.sealed_token = None
            req.last_polled_at = now
            await self.db.commit()
            return PollResult(
                access_token=plaintext,
                expires_at=token_expires,
                tenant_id=req.tenant_id,
            )

        return PollResult(
            error="expired_token",
            error_description="The device code has expired or was already used.",
        )


__all__ = ["DeviceAuthError", "DeviceAuthService", "PollResult"]
