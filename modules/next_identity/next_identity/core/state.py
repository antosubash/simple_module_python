"""Process state: the settings and the SDK clients built from them."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx
from nextidp.aio import Idp
from nextidp.errors import IdpError
from simple_module_core.runtime.crypto import derive_key

from next_identity.core.constants import (
    COOKIE_KEY_INFO,
    COOKIE_PREFIX,
    LOGGED_OUT_PATH,
    LOGIN_PATH,
    SDK_BASE_PATH,
)

if TYPE_CHECKING:
    from next_identity.core.settings import NextIdentitySettings

logger = logging.getLogger(__name__)
_HTTP_TIMEOUT_SECONDS = 5.0
# The SDK falls back to ``IDP_*`` variables; this module's settings are the only source.
_NO_ENV: dict[str, str] = {}


@dataclass
class NextIdentityState:
    """Single slot at ``app.state.next_identity``.

    A settings save swaps ``settings``. The clients are rebuilt on next use when
    a value they were built from changed, so no setting needs a restart.
    """

    settings: NextIdentitySettings
    _http: httpx.AsyncClient | None = field(default=None, repr=False)
    _sign_in: tuple[Any, Idp | None] | None = field(default=None, repr=False)
    _api: tuple[Any, Idp] | None = field(default=None, repr=False)

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS)
        return self._http

    def sign_in(self, app: Any) -> Idp | None:
        """The browser sign-in client, or ``None`` while it is not (correctly) configured."""
        s = self.settings
        secret_key = app.state.sm.settings.secret_key
        built_from = (
            secret_key,
            s.issuer,
            s.client_id,
            s.client_secret,
            s.app_url,
            s.allow_http,
        )
        if self._sign_in is None or self._sign_in[0] != built_from:
            try:
                idp = self._build_sign_in(app, secret_key)
            except IdpError as exc:
                logger.warning("Next-Identity sign-in is unavailable: %s", exc.message)
                idp = None
            self._sign_in = (built_from, idp)
        return self._sign_in[1]

    def _build_sign_in(self, app: Any, secret_key: str) -> Idp:
        from next_identity.identity.store import DatabaseSessionStore

        s = self.settings
        idp = Idp(
            http_client=self._client(),
            store=DatabaseSessionStore(app),
            issuer=s.issuer,
            client_id=s.client_id,
            client_secret=s.client_secret,
            app_url=s.app_url,
            allow_http=s.allow_http,
            secret=derive_key(secret_key, COOKIE_KEY_INFO).hex(),
            base_path=SDK_BASE_PATH,
            cookie_prefix=COOKIE_PREFIX,
            error_path=LOGIN_PATH,
            after_sign_out=LOGGED_OUT_PATH,
            sign_out_of_idp=True,
            env=_NO_ENV,
        )
        _ = idp.config  # Settings are checked on first use: do it here.
        return idp

    def api(self) -> Idp | None:
        """The bearer-token verifier, or ``None`` while no API audience is set.

        Holds no client secret, so it never introspects: otherwise any
        anonymous caller could make this app call the auth server by sending
        junk tokens. Only JWT access tokens are accepted.
        """
        s = self.settings
        if not s.api_audience or not s.issuer:
            return None
        built_from = (s.issuer, s.api_audience, s.allow_http)
        if self._api is None or self._api[0] != built_from:
            self._api = (
                built_from,
                Idp(
                    http_client=self._client(),
                    issuer=s.issuer,
                    audience=s.api_audience,
                    allow_http=s.allow_http,
                    env=_NO_ENV,
                ),
            )
        return self._api[1]

    async def aclose(self) -> None:
        client, self._http = self._http, None
        self._sign_in = self._api = None
        if client is not None:
            await client.aclose()
