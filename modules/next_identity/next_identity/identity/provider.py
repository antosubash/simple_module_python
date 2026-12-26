"""The ``AuthProvider``: who is making this request, by session cookie or bearer token."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from auth.contracts.schemas import UserContext
from auth.contracts.tokens import AUTH_KIND_BEARER, is_api_token, parse_bearer
from nextidp import AccessToken
from nextidp.errors import IdpError
from starlette.requests import Request

from next_identity.core.constants import LOGIN_PATH, LOGOUT_PATH, PROVIDER_NAME
from next_identity.identity.binding import bind, record_user, release
from next_identity.identity.roles import roles_for
from next_identity.identity.sessions import current_session

if TYPE_CHECKING:
    from next_identity.core.settings import NextIdentitySettings
    from next_identity.core.state import NextIdentityState

logger = logging.getLogger(__name__)


class NextIdentityAuthProvider:
    """Resolves users through the nextidp SDK."""

    name = PROVIDER_NAME

    def __init__(self, state: NextIdentityState) -> None:
        self._state = state

    @property
    def _settings(self) -> NextIdentitySettings:
        # Through the state object: a settings save swaps ``state.settings``.
        return self._state.settings

    def get_login_url(self, request: Request | None, next_url: str | None = None) -> str:
        return LOGIN_PATH

    def get_logout_url(self, request: Request | None) -> str:
        return LOGOUT_PATH

    def is_bearer_request(self, request: Request | None) -> bool:
        return request is not None and self._credential(request) is not None

    @staticmethod
    def _credential(request: Request) -> str | None:
        return parse_bearer(request.headers.get("authorization"))

    async def resolve_user(self, request: Request) -> UserContext | None:
        credential = self._credential(request)
        if credential is None:
            return await self.resolve_session(request)
        # An ``api_tokens`` credential belongs to that module's principal resolver.
        return None if is_api_token(credential) else await self._resolve_bearer(request, credential)

    async def resolve_session(self, request: Request) -> UserContext | None:
        idp = self._state.sign_in(request.app)
        if idp is None:
            return None
        current = await current_session(request, idp)
        if current.session is None:
            if current.ended:
                release(request)
            return None
        user = current.session.user
        user_id = await bind(
            request, current.session, issuer=idp.config.issuer, client_id=idp.config.client_id
        )
        return self._context(
            user_id, email=user.email, email_verified=user.email_verified is True, name=user.name
        )

    async def _resolve_bearer(self, request: Request, token: str) -> UserContext | None:
        idp = self._state.api()
        if idp is None:
            return None
        try:
            access = await idp.verify_access_token(token)
        except IdpError as exc:
            if not exc.is_token_error:
                logger.warning("An access token couldn't be checked (%s)", exc.code)
            return None
        if access.subject is None or not self._allowed(access):
            return None
        claims = access.claims
        email, name = claims.get("email"), claims.get("name")
        email = email if isinstance(email, str) else None
        name = name if isinstance(name, str) else None
        user_id = await record_user(
            request,
            issuer=idp.api_config.issuer,
            subject=access.subject,
            email=email,
            name=name,
            throttle_login=True,
        )
        ctx = self._context(
            user_id, email=email, email_verified=claims.get("email_verified") is True, name=name
        )
        ctx.auth_kind = AUTH_KIND_BEARER
        return ctx

    def _allowed(self, access: AccessToken) -> bool:
        """A person's token, from a client that may call this API. Fails closed."""
        s = self._settings
        if access.is_service or not access.client_id:
            return False
        if access.client_id == s.client_id or access.client_id in s.api_allowed_client_ids:
            return True
        logger.info("Access token from a client not in api_allowed_client_ids")
        return False

    def _context(
        self, user_id: str, *, email: str | None, email_verified: bool, name: str | None
    ) -> UserContext:
        return UserContext(
            id=user_id,
            email=email or "",
            email_verified=bool(email) and email_verified,
            name=name or email or "",
            roles=roles_for(self._settings, email=email, email_verified=email_verified),
        )
