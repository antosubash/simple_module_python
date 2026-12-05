"""Generic OpenID Connect client with S256 PKCE, nonce and validated ID token (#1222).

Mirrors :mod:`users.oauth.microsoft` so generic OIDC providers (Keycloak,
OpenIddict, Authentik, Auth0, Zitadel, ...) send ``code_challenge`` / ``nonce``
and derive the signed-in identity from a cryptographically verified ID token
with issuer-scoped ``(iss, sub)`` linking.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any, get_args
from urllib.parse import urlsplit

import httpx
from auth.oidc_common.jwks import JWKSCache
from httpx_oauth.clients.openid import OpenIDConfigurationError
from httpx_oauth.oauth2 import BaseOAuth2, OAuth2ClientAuthMethod

from users.core.oauth_settings import entra_issuer_tenant
from users.oauth.identity import OAuthIdentity, text_or_none
from users.oauth.microsoft import (
    IdTokenError,
    _entra_proven_addresses,
    _guest_account,
    _validated_id_token,
)

_SCOPES = ["openid", "profile", "email"]
_REQUIRED_DISCOVERY_KEYS = ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri")
_WELL_KNOWN_SUFFIX = "/.well-known/openid-configuration"
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _allowed_url(url: str) -> bool:
    """HTTPS, or plain HTTP to loopback only, with no embedded credentials or templates."""
    parts = urlsplit(url)
    if not parts.hostname or parts.username or parts.password or "{" in url:
        return False
    return parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in _LOOPBACK_HOSTS)


def _select_auth_method(
    doc: dict[str, Any], key: str, default: OAuth2ClientAuthMethod = "client_secret_basic"
) -> OAuth2ClientAuthMethod:
    raw = doc.get(key)
    supported = get_args(OAuth2ClientAuthMethod)
    if isinstance(raw, list):
        for method in raw:
            if method in supported:
                return method
    return default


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
        allowed_issuers: Collection[str] = (),
        trust_email_from_issuer: bool = False,
        entra_require_member_claim: bool = False,
    ) -> None:
        doc = _fetch_discovery(openid_configuration_endpoint)
        self.openid_configuration = doc
        self.issuer: str = doc["issuer"]
        self._allowed_issuers = frozenset(allowed_issuers)
        self._trust_email_from_issuer = trust_email_from_issuer
        self._entra_require_member_claim = entra_require_member_claim
        self.jwks_uri: str = doc["jwks_uri"]
        userinfo = doc.get("userinfo_endpoint")
        self.userinfo_endpoint: str | None = (
            userinfo if isinstance(userinfo, str) and _allowed_url(userinfo) else None
        )
        revocation = doc.get("revocation_endpoint")
        revocation_endpoint = (
            revocation if isinstance(revocation, str) and _allowed_url(revocation) else None
        )
        refresh_supported = "refresh_token" in doc.get("grant_types_supported", [])
        self._jwks = JWKSCache(self.jwks_uri, issuer=self.issuer, audience=client_id)
        super().__init__(
            client_id,
            client_secret,
            authorize_endpoint=doc["authorization_endpoint"],
            access_token_endpoint=doc["token_endpoint"],
            refresh_token_endpoint=doc["token_endpoint"] if refresh_supported else None,
            revoke_token_endpoint=revocation_endpoint,
            name=name,
            base_scopes=base_scopes or list(_SCOPES),
            token_endpoint_auth_method=_select_auth_method(
                doc, "token_endpoint_auth_methods_supported"
            ),
            revocation_endpoint_auth_method=(
                _select_auth_method(doc, "revocation_endpoint_auth_methods_supported")
                if revocation_endpoint
                else None
            ),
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
        claims = await _validated_id_token(id_token, nonce, self._jwks)
        sub = text_or_none(claims.get("sub"))
        if sub is None:
            raise IdTokenError("ID token has no subject")
        issuer = text_or_none(claims.get("iss"))
        if issuer != self.issuer:
            raise IdTokenError("ID token issuer mismatch")
        if self._allowed_issuers and issuer not in self._allowed_issuers:
            raise IdTokenError("ID token issuer is not allowed")
        tenant = entra_issuer_tenant(issuer)
        if tenant is not None and claims.get("tid") != tenant:
            raise IdTokenError("ID token tenant mismatch")
        # An operator who pins Entra issuers admits only that tenant's members;
        # without a pin, sign-in behaves as before #1370 (guests allowed, never
        # verified by issuer trust, which needs the pin anyway).
        if (
            self._allowed_issuers
            and tenant is not None
            and (
                _guest_account(claims, tenant)
                # _guest_account already refuses any other acct value; strict mode
                # also refuses a missing or non-int/str one (#1382).
                or (self._entra_require_member_claim and type(claims.get("acct")) not in (int, str))
            )
        ):
            raise IdTokenError("Entra guest accounts are not allowed")
        issuer_vouches = (
            self._trust_email_from_issuer
            and issuer in self._allowed_issuers
            and "email_verified" not in claims
        )

        email = text_or_none(claims.get("email"))
        # Issuer trust requires absence, so null must remain distinct from a missing claim.
        missing_verified = object()
        raw_verified = claims.get("email_verified", missing_verified)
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
                    if raw_verified is not False:
                        raw_verified = profile.get("email_verified", missing_verified)
                elif (
                    isinstance(profile_email := profile.get("email"), str)
                    and profile_email.casefold() == email.casefold()
                    and (
                        profile.get("email_verified") is False
                        or (
                            issuer_vouches
                            and "email_verified" in profile
                            and profile["email_verified"] is not True
                        )
                    )
                ):
                    raw_verified = profile["email_verified"]
                if username is None:
                    username = text_or_none(profile.get("preferred_username"))
                if display_name is None:
                    display_name = text_or_none(profile.get("name"))

        if issuer_vouches and tenant is not None and email is not None:
            # Entra's ``email`` is editable and unverified; vouch only for the
            # sign-in name or a domain-verified (``xms_edov``) email, the rule the
            # built-in microsoft provider applies.
            # Match linking's lower(), since casefold() merges distinct addresses.
            issuer_vouches = any(
                email.lower() == address.lower() for address in _entra_proven_addresses(claims)
            )
        identity = OAuthIdentity(
            account_id=sub,
            email=email,
            email_verified=raw_verified is True
            or (issuer_vouches and raw_verified is missing_verified and email is not None),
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
    """Fetch and validate an OIDC discovery document (OIDC Discovery 1.0 §4.3)."""
    if not _allowed_url(url):
        raise OpenIDConfigurationError(
            "OIDC discovery URL must use HTTPS (or loopback HTTP in development)"
        )
    try:
        with httpx.Client(timeout=10.0) as client:
            response = client.get(url)
            response.raise_for_status()
            doc = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise OpenIDConfigurationError(str(exc)) from exc
    if not isinstance(doc, dict) or not all(
        isinstance(doc.get(key), str) and _allowed_url(doc[key]) for key in _REQUIRED_DISCOVERY_KEYS
    ):
        raise OpenIDConfigurationError("OIDC discovery document missing valid HTTPS endpoints")
    # OIDC Discovery 1.0 §4.3: issuer must match the configured discovery URL's issuer prefix.
    stripped = url.split("?", 1)[0].split("#", 1)[0]
    if stripped.endswith(_WELL_KNOWN_SUFFIX):
        expected_issuer = stripped[: -len(_WELL_KNOWN_SUFFIX)].rstrip("/")
        if doc["issuer"].rstrip("/") != expected_issuer:
            raise OpenIDConfigurationError(
                f"OIDC discovery issuer {doc['issuer']!r} does not match discovery URL"
            )
    return doc
