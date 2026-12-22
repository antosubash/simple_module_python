"""The 403 ``RequiresSignedUrl`` raises for a link that does not verify."""

from __future__ import annotations

from fastapi import HTTPException
from simple_module_core.runtime.signed_urls import SignedUrlError, SignedUrlErrorCode

from simple_module_hosting.auth.token_guard import SIGNED_URL_RESPONSE_HEADERS

__all__ = ["SignedUrlDenied"]


class SignedUrlDenied(HTTPException):
    """A refused signed link: a 403 that says why.

    Browsers get the error page with its own translated text for an expired or a
    broken link; API clients get ``detail``. A module that can offer a new link
    registers an exception handler for this class and checks ``code``.
    """

    def __init__(self, error: SignedUrlError) -> None:
        super().__init__(403, detail=error.message, headers=dict(SIGNED_URL_RESPONSE_HEADERS))
        self.code = error.code

    @property
    def reason(self) -> str:
        """The error page's code for it."""
        return "link_expired" if self.code is SignedUrlErrorCode.EXPIRED else "link_invalid"
