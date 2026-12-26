"""User directory over everyone who has signed in."""

from auth.oidc_common.directory import CacheDirectory

from next_identity.models import NextIdentityUser


class NextIdentityDirectory(CacheDirectory):
    def __init__(self) -> None:
        super().__init__(NextIdentityUser)
