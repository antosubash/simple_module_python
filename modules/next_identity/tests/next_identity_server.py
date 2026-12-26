"""A stand-in Next-Identity Server: rotating refresh tokens, revocation and logout tokens."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
from simple_module_test import OidcTestIssuer

ISSUER = "https://auth.example.com"
APP_URL = "https://app.example.com"
CLIENT_ID = "my-app"
API_AUDIENCE = "https://api.example.com"
LOGOUT_EVENT = "http://schemas.openid.net/event/backchannel-logout"


class NextIdentityServer:
    """Answers through ``httpx_mock``. Reusing a spent refresh token revokes the family."""

    def __init__(self) -> None:
        self.keys = OidcTestIssuer(ISSUER)
        self.claims = {
            "sub": "user-1",
            "email": "alice@example.com",
            "email_verified": True,
            "name": "Alice",
            "sid": "sid-1",
        }
        self.expires_in = 600
        self.down = False
        self.refreshes = 0
        self.revoked: list[str] = []
        self._family_revoked = False
        self._generation = 0
        self._current_refresh = ""
        self._pending: dict[str, dict[str, str]] = {}

    async def answer(self, request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0)  # intentional-sleep: a real request yields to other tasks
        path = request.url.path
        if path == "/.well-known/openid-configuration":
            document = self.keys.discovery() | {
                "revocation_endpoint": f"{ISSUER}/revoke",
                "end_session_endpoint": f"{ISSUER}/end-session",
            }
            return httpx.Response(200, json=document)
        if path == "/keys":
            return httpx.Response(200, json=self.keys.jwks())
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if path == "/revoke":
            self.revoked.append(form["token"])
            return httpx.Response(200)
        assert path == "/token", path
        if self.down:
            return httpx.Response(503)
        if form["grant_type"] == "refresh_token":
            return self._refresh(form)
        return self._exchange(form)

    def authorize(self, location: str) -> str:
        """The person signs in: the callback path the visitor is sent back to."""
        query = {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}
        assert query["code_challenge_method"] == "S256"
        code = f"code-{len(self._pending)}"
        self._pending[code] = query
        back = urlencode({"code": code, "state": query["state"]})
        return f"{urlsplit(query['redirect_uri']).path}?{back}"

    def _exchange(self, form: dict[str, str]) -> httpx.Response:
        query = self._pending.pop(form["code"])
        digest = hashlib.sha256(form["code_verifier"].encode()).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        assert challenge == query["code_challenge"]
        self._family_revoked = False
        return self._tokens(nonce=query["nonce"])

    def _refresh(self, form: dict[str, str]) -> httpx.Response:
        self.refreshes += 1
        if self._family_revoked or form["refresh_token"] != self._current_refresh:
            self._family_revoked = True
            return httpx.Response(400, json={"error": "invalid_grant"})
        return self._tokens()

    def _tokens(self, **extra: str) -> httpx.Response:
        self._generation += 1
        self._current_refresh = f"refresh-{self._generation}"
        return httpx.Response(
            200,
            json={
                "access_token": f"access-{self._generation}",
                "token_type": "Bearer",
                "expires_in": self.expires_in,
                "refresh_token": self._current_refresh,
                "id_token": self.keys.sign({"aud": CLIENT_ID, **self.claims, **extra}),
            },
        )

    def _sign(self, claims: dict, typ: str) -> str:
        now = int(time.time())
        payload = {"iss": ISSUER, "iat": now, "exp": now + 300, **claims}
        headers = {"kid": self.keys.kid, "typ": typ}
        return jwt.encode(payload, self.keys._key, algorithm="RS256", headers=headers)

    def access_token(self, **claims: object) -> str:
        base = {"aud": API_AUDIENCE, "sub": "user-1", "client_id": CLIENT_ID}
        return self._sign(base | claims, "at+jwt")

    def logout_token(self, **claims: object) -> str:
        base = {"aud": CLIENT_ID, "sid": "sid-1", "events": {LOGOUT_EVENT: {}}}
        return self._sign(base | claims, "logout+jwt")
