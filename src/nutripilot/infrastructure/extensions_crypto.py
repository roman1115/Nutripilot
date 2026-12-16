"""AEAD secret encryption and masking for custom MCP authentication tokens."""

from __future__ import annotations

import base64
import hashlib
import os
from typing import TYPE_CHECKING

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

if TYPE_CHECKING:
    from nutripilot.config import Settings

_DEV_KEY_MATERIAL = b"nutripilot-dev-extensions-secret-key-v1"
_VERSION_PREFIX = "v1:"


class ExtensionsSecretError(ValueError):
    """Base error for extension credential encryption and decryption."""


class ExtensionsSecretKeyMissingError(ExtensionsSecretError):
    """Raised when production secret operations run without EXTENSIONS_SECRET_KEY."""


class SecretDecryptionError(ExtensionsSecretError):
    """Raised when a stored secret token cannot be authenticated or decrypted."""


class ExtensionsSecretBox:
    """AES-256-GCM box for encrypting custom MCP credentials at rest."""

    def __init__(self, key_bytes: bytes | None, *, missing_in_production: bool = False) -> None:
        if key_bytes is not None and len(key_bytes) != 32:
            raise ValueError("AEAD key must be 32 bytes")
        self._key = key_bytes
        self._missing_in_production = missing_in_production

    @classmethod
    def from_settings(cls, settings: Settings) -> ExtensionsSecretBox:
        raw_secret = (settings.extensions_secret_key or "").strip()
        if raw_secret:
            derived = hashlib.sha256(raw_secret.encode("utf-8")).digest()
            return cls(derived)
        if settings.app_mode == "production":
            return cls(None, missing_in_production=True)
        derived = hashlib.sha256(_DEV_KEY_MATERIAL).digest()
        return cls(derived)

    @classmethod
    def from_raw_secret(cls, secret: str) -> ExtensionsSecretBox:
        cleaned = secret.strip()
        if not cleaned:
            raise ExtensionsSecretKeyMissingError("Secret key cannot be empty")
        return cls(hashlib.sha256(cleaned.encode("utf-8")).digest())

    def _require_cipher(self) -> AESGCM:
        if self._missing_in_production or self._key is None:
            raise ExtensionsSecretKeyMissingError(
                "EXTENSIONS_SECRET_KEY is required in production to store custom MCP credentials."
            )
        return AESGCM(self._key)

    def encrypt(self, plaintext: str) -> str:
        if not plaintext:
            raise ValueError("Secret plaintext cannot be empty")
        cipher = self._require_cipher()
        nonce = os.urandom(12)
        ciphertext = cipher.encrypt(nonce, plaintext.encode("utf-8"), None)
        encoded = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
        return f"{_VERSION_PREFIX}{encoded}"

    def decrypt(self, token: str) -> str:
        if not token.startswith(_VERSION_PREFIX):
            raise SecretDecryptionError("Unsupported secret ciphertext version")
        cipher = self._require_cipher()
        payload = token[len(_VERSION_PREFIX) :]
        try:
            raw = base64.urlsafe_b64decode(payload.encode("ascii"))
        except Exception as exc:
            raise SecretDecryptionError("Malformed secret ciphertext") from exc
        if len(raw) <= 12:
            raise SecretDecryptionError("Truncated secret ciphertext")
        nonce, ciphertext = raw[:12], raw[12:]
        try:
            plaintext_bytes = cipher.decrypt(nonce, ciphertext, None)
        except InvalidTag as exc:
            raise SecretDecryptionError("Secret authentication failed") from exc
        return plaintext_bytes.decode("utf-8")

    @staticmethod
    def mask_secret(plaintext: str) -> str:
        cleaned = plaintext.strip()
        if len(cleaned) <= 8:
            return "****"
        return f"{cleaned[:3]}****{cleaned[-4:]}"
