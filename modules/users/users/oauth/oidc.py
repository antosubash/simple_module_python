"""Generic OpenID Connect client with S256 PKCE, nonce and validated ID token (#1222).

Mirrors :mod:`users.oauth.microsoft` so generic OIDC providers (Keycloak,
OpenIddict, Authentik, Auth0, Zitadel, ...) send ``code_challenge`` / ``nonce``
and derive the signed-in identity from a cryptographically verified ID token
with issuer-scoped ``(iss, sub)`` linking.
"""

from __future__ import annotations

import secrets
from collections.abc import Collection
from typing import Any

import httpx
from auth.oidc_common.jwks import JWKSCache
from httpx_oauth.clients.openid import OpenIDConfigurationError
from httpx_oauth.oauth2 import BaseOAuth2

from users.oauth.identity import OAuthIdentity, text_or_none
from users.oauth.microsoft import IdTokenError

_SCOPES = ["openid", "profile", "email"]
_REQUIRED_DISCOVERY_KEYS = ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri")


class GenericOidc(BaseOAuth2[dict[str, Any]]):
    """Generic OIDC provider using S256 PKCE, nonce and JWKS-verified ID tokens."""

    uses_pkce = True

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        openid_configuration_endpoint: str,
        *,
        name: str = "oidc",
        base_scopes: list[str] | None = None,
    ) -> None:
        doc = _fetch_discovery(openid_configuration_endpoint)
        self.openid_configuration = doc
        self.issuer: str = doc["issuer"]
        self.jwks_uri: str = doc["jwks_uri"]
        self.userinfo_endpoint: str | None = (
            doc["userinfo_endpoint"]
            if isinstance(doc.get("userinfo_endpoint"), str) and doc["userinfo_endpoint"]
            else None
        )
        self._jwks = JWKSCache(self.jwks_uri, issuer=self.issuer, audience=client_id)
        super().__init__(
            client_id,
            client_secret,
            authorize_endpoint=doc["authorization_endpoint"],
            access_token_endpoint=doc["token_endpoint"],
            refresh_token_endpoint=doc["token_endpoint"],
            name=name,
            base_scopes=base_scopes or list(_SCOPES),
        )

    async def identity(
        self,
        token: dict[str, Any],
        nonce: str | None,
        *,
        trust_email: bool = False,
        trusted_domains: Collection[str] = (),
    ) -> OAuthIdentity:
        """Validate the ID token and return an issuer-scoped :class:`OAuthIdentity`."""
        del trust_email
        id_token = token.get("id_token")
        if not isinstance(id_token, str) or not id_token or not nonce:
            raise IdTokenError("ID token or nonce missing")
        claims = await self._jwks.validate_jwt(id_token)
        if claims is None:
            raise IdTokenError("ID token validation failed")
        claimed_nonce = claims.get("nonce")
        if not isinstance(claimed_nonce, str) or not secrets.compare_digest(
            claimed_nonce.encode(), nonce.encode()
        ):
            raise IdTokenError("ID token nonce mismatch")
        sub = text_or_none(claims.get("sub"))
        if sub is None:
            raise IdTokenError("ID token has no subject")
        issuer = text_or_none(claims.get("iss"))
        if issuer != self.issuer:
            raise IdTokenError("ID token issuer mismatch")

        email = text_or_none(claims.get("email"))
        raw_verified = claims.get("email_verified")
        username = text_or_none(claims.get("preferred_username"))
        display_name = text_or_none(claims.get("name"))

        # Enrich missing profile claims from userinfo if available, verifying sub match
        # per OIDC Core §5.3.4 so a mismatched userinfo response is never trusted.
        access_token = token.get("access_token")
        if (
            (email is None or display_name is None or username is None)
            and self.userinfo_endpoint
            and isinstance(access_token, str)
            and access_token
        ):
            profile = await self._fetch_userinfo(access_token)
            if profile is not None and profile.get("sub") == sub:
                if email is None:
                    email = text_or_none(profile.get("email"))
                    raw_verified = profile.get("email_verified")
                if username is None:
                    username = text_or_none(profile.get("preferred_username"))
                if display_name is None:
                    display_name = text_or_none(profile.get("name"))

        identity = OAuthIdentity(
            account_id=sub,
            email=email,
            email_verified=raw_verified is True,
            subject=sub,
            issuer=issuer,
            username=username,
            display_name=display_name,
            domain_trust_allowed=raw_verified is not False,
        )
        return identity.trusting(trusted_domains)

    async def _fetch_userinfo(self, access_token: str) -> dict[str, Any] | None:
        if not self.userinfo_endpoint:
            return None
        try:
            async with self.get_httpx_client() as client:
                response = await client.get(
                    self.userinfo_endpoint,
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if response.status_code >= 400:
                    return None
                data = response.json()
                return data if isinstance(data, dict) else None
        except (httpx.HTTPError, ValueError):
            return None


def _fetch_discovery(url: str) -> dict[str, Any]:
    """Fetch and validate an OIDC discovery document synchronously (off-loop via OidcDiscovery)."""
    try:
        with httpx.Client(timeout=10.0) as client:
            response = client.get(url)
            response.raise_for_status()
            doc = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise OpenIDConfigurationError(str(exc)) from exc
    if not isinstance(doc, dict) or not all(
        isinstance(doc.get(key), str) and doc[key].strip() for key in _REQUIRED_DISCOVERY_KEYS
    ):
        raise OpenIDConfigurationError("OIDC discovery document missing required endpoints")
    return doc
