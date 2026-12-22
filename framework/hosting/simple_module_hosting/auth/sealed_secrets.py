"""Encrypt the secrets a module stores in the database, with key rotation.

One :class:`SealedSecrets` per module, built at import time and attached to the
app in ``register_settings``::

    secrets = SealedSecrets(
        "sm_billing",
        label="Billing setting",
        fix="re-save it on /admin/billing/connection",
        unreadable=BillingKeyUnreadableError,
    )

    def register_settings(self, app):
        secrets.attach(app)

Stored formats:

- ``enc:v2:<fernet>`` is written. The Fernet key is HKDF-SHA256 of the app's
  ``secret_key`` with ``info`` ``<package>:settings``, so no two modules share one.
- ``enc:v1:<fernet>`` (plain SHA-256 of the secret) is only read, with one
  warning per field. The ``simple_module_*`` add-ons wrote it before 0.0.16.
- Any other ``enc:`` prefix is unreadable, never plaintext.
- No prefix is plaintext from before sealing: returned, with one warning per field.

Values are opened with the current secret first, then with the retired ones
(:func:`previous_secrets`). Those are read only for a value the current secret
does not open, so a malformed variable never breaks what is current.
"""

from __future__ import annotations

import logging
import weakref
from base64 import urlsafe_b64encode
from collections.abc import Callable
from functools import lru_cache
from hashlib import sha256
from typing import TYPE_CHECKING, Any

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from simple_module_core.modules.app_state import get_host_services, get_services
from simple_module_core.runtime.crypto import derive_key

from simple_module_hosting.auth._secret_env import (
    ADDON_PREVIOUS_ENV,
    PREVIOUS_ENV,
    SECRET_ENV,
    clear_env_cache,
    env_secret,
    explicit_secret,
    previous_secrets,
)

if TYPE_CHECKING:
    from fastapi import FastAPI

ENC_V1 = "enc:v1:"
ENC_V2 = "enc:v2:"
_ENC = "enc:"


def is_sealed(value: str) -> bool:
    """Whether ``value`` carries an ``enc:`` prefix of any version."""
    return value.startswith(_ENC)


def _v1_key(secret: str) -> bytes:
    return urlsafe_b64encode(sha256(secret.encode()).digest())


@lru_cache(maxsize=64)
def _fernet(secrets: tuple[str, ...], version: str, info: bytes) -> MultiFernet:
    # Keyed by the secrets: the provider is asked on every call, so a rotated
    # secret applies to the very next one.
    return MultiFernet(
        [
            Fernet(urlsafe_b64encode(derive_key(s, info)) if version == ENC_V2 else _v1_key(s))
            for s in secrets
        ]
    )


def _app_settings(ref: weakref.ref[FastAPI]) -> Any:
    app = ref()
    if app is None:
        return None
    # The host container is there first: ``app.state.sm`` is assigned after
    # ``register_settings``.
    settings = getattr(get_services(app), "settings", None)
    return settings or getattr(get_host_services(app), "settings", None)


class SealedSecrets:
    """Seals and opens one module's stored secrets."""

    def __init__(
        self,
        package: str,
        *,
        label: str,
        fix: str,
        unreadable: Callable[[str], Exception],
        env_fallback: bool = False,
    ) -> None:
        """
        ``package`` names the key: changing it strands every stored value.
        ``label`` and ``fix`` word the warnings ("<label> 'field' is stored
        unencrypted; <fix>"). ``unreadable(field)`` builds the error for a value
        no key opens. ``env_fallback`` lets a process with no app (a Celery
        worker) read ``SM_SECRET_KEY``; without it, no app means no secret.
        """
        if not package.strip():
            raise ValueError("SealedSecrets needs the module's package name")
        self._package = package
        self._label = label
        self._fix = fix
        self._unreadable = unreadable
        self._env_fallback = env_fallback
        self._info = f"{package}:settings".encode()
        self._logger = logging.getLogger(f"{package}.sealed_secrets")
        self._provider: Callable[[], str] | None = None
        self._app: weakref.ref[FastAPI] | None = None
        self._warned: set[tuple[str, str]] = set()

    # --- where the secret comes from ---------------------------------------

    def attach(self, app: FastAPI) -> None:
        """Use ``app``'s live ``secret_key``. Held weakly: a discarded app is not kept alive."""
        ref = weakref.ref(app)
        self._app = ref
        self._provider = lambda: getattr(_app_settings(ref), "secret_key", "") or ""

    def set_provider(self, provider: Callable[[], str] | None) -> None:
        """Use ``provider()`` as the secret (a worker, a script); ``None`` detaches."""
        self._app = None
        self._provider = provider

    @property
    def has_provider(self) -> bool:
        """Whether a live app or an explicit provider supplies the secret.

        False once the attached app is garbage collected. A live app whose
        ``secret_key`` is empty still counts, so sealing raises there instead
        of writing plaintext.
        """
        if self._provider is None:
            return False
        return self._app is None or self._app() is not None

    def current_secret(self) -> str:
        """The secret values are sealed with; ``RuntimeError`` when there is none."""
        secret = self._provider() if self._provider is not None else ""
        if not secret.strip() and self._env_fallback:
            secret = env_secret()
        if not secret.strip():
            source = (
                f"{SECRET_ENV} is not set" if self._env_fallback else "The app has no secret_key"
            )
            raise RuntimeError(f"{source}: {self._package} needs it to encrypt its stored secrets")
        return secret

    def _retired(self, current: str) -> tuple[str, ...]:
        settings = _app_settings(self._app) if self._app is not None else None
        injected = getattr(settings, "previous_secret_keys", None) or ()
        merged = dict.fromkeys((*injected, *previous_secrets()))
        return tuple(s for s in merged if s != current and s.strip())

    # --- sealing and opening -----------------------------------------------

    def encrypt(self, plain: str) -> str:
        """Encrypt ``plain`` for storage, always in the current format."""
        sealer = _fernet((self.current_secret(),), ENC_V2, self._info)
        return ENC_V2 + sealer.encrypt(plain.encode()).decode()

    def seal(self, value: str | None) -> str:
        """Encrypt a plaintext value; keep an empty or already sealed one.

        For a pydantic ``PlainSerializer`` on a settings field. Without
        ``env_fallback``, a process with no live app gets the value back as it
        is, so hydrating settings there can still dump a legacy value.
        """
        text = (value or "").strip()
        if not text or is_sealed(text) or not (self._env_fallback or self.has_provider):
            return text
        return self.encrypt(text)

    def decrypt(self, stored: str | None, field: str) -> str:
        """The plaintext of a stored value; raises ``unreadable(field)`` when no key opens it."""
        if not stored:
            return ""
        for version in (ENC_V2, ENC_V1):
            if stored.startswith(version):
                plain = self._open(stored.removeprefix(version), version, field)
                if version == ENC_V1:
                    self._warn_once(field, "in the v1 format")
                return plain
        if is_sealed(stored):
            raise self._unreadable(field)
        self._warn_once(field, "unencrypted")
        return stored

    def reencrypt(self, stored: str | None, field: str) -> str | None:
        """``stored`` sealed under the current secret in the current format.

        ``None`` when it is empty or already that. Plaintext is sealed too.
        """
        if not stored:
            return None
        if stored.startswith(ENC_V2):
            current = _fernet((self.current_secret(),), ENC_V2, self._info)
            if _try_open(current, stored.removeprefix(ENC_V2)) is not None:
                return None
        return self.encrypt(self.decrypt(stored, field))

    def _open(self, token: str, version: str, field: str) -> str:
        current = self.current_secret()
        plain = _try_open(_fernet((current,), version, self._info), token)
        if plain is None and (retired := self._retired(current)):
            plain = _try_open(_fernet(retired, version, self._info), token)
        if plain is None:
            raise self._unreadable(field)
        return plain

    def _warn_once(self, field: str, how: str) -> None:
        # One line per field is signal, one per read is noise.
        if (field, how) not in self._warned:
            self._warned.add((field, how))
            self._logger.warning("%s %r is stored %s; %s", self._label, field, how, self._fix)


def _try_open(fernet: MultiFernet, token: str) -> str | None:
    try:
        return fernet.decrypt(token.encode()).decode()
    except InvalidToken:
        return None


__all__ = [
    "ADDON_PREVIOUS_ENV",
    "ENC_V1",
    "ENC_V2",
    "PREVIOUS_ENV",
    "SealedSecrets",
    "clear_env_cache",
    "env_secret",
    "explicit_secret",
    "is_sealed",
    "previous_secrets",
]
