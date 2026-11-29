"""Runtime token signing keys derived from the host root."""

import base64
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

from simple_module_core.runtime.crypto import derive_key


@dataclass(frozen=True)
class TokenSecrets:
    reset_password_token_secret: str
    verification_token_secret: str


def _resolve(root: str, label: bytes) -> str:
    return base64.urlsafe_b64encode(derive_key(root, label)).decode()


def resolve_token_secrets(root: str) -> TokenSecrets:
    """Derive purpose-specific signing keys from the host root with HKDF."""
    return TokenSecrets(
        reset_password_token_secret=_resolve(root, b"simple-module/v1/users/password-reset"),
        verification_token_secret=_resolve(root, b"simple-module/v1/users/email-verification"),
    )


class RuntimeTokenSecrets:
    """Follow the current host root, including its first-run persistence swap."""

    def __init__(self, root: Callable[[], str]) -> None:
        self._root = root
        self._resolve = lru_cache(maxsize=1)(resolve_token_secrets)

    @property
    def reset_password_token_secret(self) -> str:
        return self._resolve(self._root()).reset_password_token_secret

    @property
    def verification_token_secret(self) -> str:
        return self._resolve(self._root()).verification_token_secret


class TokenSecretsMixin:
    """Managers read signing keys when used, rather than capturing them at init."""

    _token_secrets: TokenSecrets | RuntimeTokenSecrets

    @property
    def reset_password_token_secret(self) -> str:
        return self._token_secrets.reset_password_token_secret

    @property
    def verification_token_secret(self) -> str:
        return self._token_secrets.verification_token_secret
