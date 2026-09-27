"""Encryption for third-party credentials stored in the database (Shopify
tokens today). Fernet (AES-128-CBC + HMAC-SHA256) with a key from
INTEGRATION_ENCRYPTION_KEY — never stored in the DB it protects."""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from app.config import settings


class EncryptionNotConfiguredError(RuntimeError):
    pass


def _fernet() -> Fernet:
    if not settings.integration_encryption_key:
        raise EncryptionNotConfiguredError(
            "INTEGRATION_ENCRYPTION_KEY is not set — refusing to store integration credentials unencrypted."
        )
    return Fernet(settings.integration_encryption_key.encode())


def encrypt(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt(ciphertext: str) -> str:
    try:
        return _fernet().decrypt(ciphertext.encode()).decode()
    except InvalidToken as exc:
        raise RuntimeError("Stored credential can't be decrypted — was INTEGRATION_ENCRYPTION_KEY changed?") from exc
