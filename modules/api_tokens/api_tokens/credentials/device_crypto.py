"""Cryptographic helpers for RFC 8628 device authorization requests."""

from __future__ import annotations

import base64
import hashlib
import secrets

from cryptography.fernet import Fernet, InvalidToken
from simple_module_core.runtime.crypto import derive_key

# 32-character unambiguous alphabet: omits 0/O and 1/I/L (5 bits per character).
USER_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
USER_CODE_LENGTH = 8
DEVICE_CODE_BYTES = 32
_SEAL_INFO = b"simple_module:api_tokens:device_seal:v1"


def hash_code(value: str) -> str:
    """Lowercase SHA-256 hex digest of a device or normalized user code."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def generate_device_code() -> str:
    """High-entropy URL-safe device code (256 bits)."""
    return secrets.token_urlsafe(DEVICE_CODE_BYTES)


def generate_user_code() -> str:
    """Unambiguous 8-character user code formatted as ``XXXX-XXXX``."""
    raw = "".join(secrets.choice(USER_CODE_ALPHABET) for _ in range(USER_CODE_LENGTH))
    return f"{raw[:4]}-{raw[4:]}"


def normalize_user_code(raw: str) -> str | None:
    """Normalize user input to 8 uppercase characters, or ``None`` if invalid."""
    cleaned = "".join(ch for ch in raw.upper() if ch not in ("-", " ", "\t", "\n", "\r"))
    if len(cleaned) != USER_CODE_LENGTH or any(ch not in USER_CODE_ALPHABET for ch in cleaned):
        return None
    return cleaned


def format_user_code(normalized: str) -> str:
    """Format a normalized 8-char user code as ``XXXX-XXXX``."""
    return f"{normalized[:4]}-{normalized[4:]}"


def _fernet(secret_key: str) -> Fernet:
    key = base64.urlsafe_b64encode(derive_key(secret_key, _SEAL_INFO))
    return Fernet(key)


def seal_token(plaintext: str, secret_key: str) -> str:
    """Encrypt a plaintext PAT at rest using a purpose-derived Fernet key."""
    return _fernet(secret_key).encrypt(plaintext.encode("utf-8")).decode("ascii")


def unseal_token(sealed: str, secret_key: str) -> str:
    """Decrypt a sealed PAT; raises :class:`InvalidToken` if invalid or tampered."""
    return _fernet(secret_key).decrypt(sealed.encode("ascii")).decode("utf-8")


__all__ = [
    "USER_CODE_ALPHABET",
    "USER_CODE_LENGTH",
    "InvalidToken",
    "format_user_code",
    "generate_device_code",
    "generate_user_code",
    "hash_code",
    "normalize_user_code",
    "seal_token",
    "unseal_token",
]
