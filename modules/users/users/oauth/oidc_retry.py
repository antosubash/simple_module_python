"""Request-driven recovery after generic OIDC discovery fails at boot."""

from __future__ import annotations

import asyncio
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from users.core.settings import UsersSettings
    from users.oauth.oidc import GenericOidc


def oidc_client_factory(settings: UsersSettings) -> partial[GenericOidc]:
    """Capture client settings now, even when discovery is deferred."""
    from users.oauth.oidc import GenericOidc

    return partial(
        GenericOidc,
        settings.oauth_oidc_client_id,
        settings.oauth_oidc_client_secret,
        settings.oauth_oidc_discovery_url,
        name="oidc",
        allowed_issuers=settings.oauth_oidc_allowed_issuers,
        trust_email_from_issuer=settings.oauth_oidc_trust_email_from_issuer,
        entra_require_member_claim=settings.oauth_oidc_entra_require_member_claim,
    )


class OidcDiscoveryUnavailableError(Exception):
    """Configured SSO is temporarily unavailable, rather than disabled."""


class OidcDiscovery:
    """Keep one retry schedule and successful client per settings snapshot."""

    uses_pkce = True

    def __init__(self, settings: UsersSettings):
        self._build = oidc_client_factory(settings)
        self._clock = monotonic
        self._next_attempt = self._clock() + 30
        self._delay = 60
        self._attempt: asyncio.Task[GenericOidc] | None = None
        self._client: GenericOidc | None = None

    async def resolve(self) -> GenericOidc:
        if self._client is not None:
            return self._client
        if self._attempt is None:
            if self._clock() < self._next_attempt:
                raise OidcDiscoveryUnavailableError
            self._attempt = asyncio.create_task(self._discover())
        # A disconnected caller must not discard recovery or release the single attempt.
        return await asyncio.shield(self._attempt)

    async def _discover(self) -> GenericOidc:
        from httpx_oauth.clients.openid import OpenIDConfigurationError

        try:
            # GenericOidc performs synchronous HTTP in its constructor; keep it off the event loop.
            self._client = await asyncio.to_thread(self._build)
            return self._client
        except (OpenIDConfigurationError, ValueError, KeyError, TypeError, IndexError):
            self._next_attempt = self._clock() + self._delay
            self._delay = min(self._delay * 2, 600)
            raise OidcDiscoveryUnavailableError from None
        finally:
            self._attempt = None
