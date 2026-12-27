import base64
import hashlib
import hmac
import os
import secrets
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

MIN_KEY_LENGTH = 32


class DecryptError(Exception):
    """The value was encrypted with a different key."""


class Vault:
    """Encrypts credentials before they are stored."""

    def __init__(self, secret: str) -> None:
        digest = hashlib.sha256(secret.encode()).digest()
        self._fernet = Fernet(base64.urlsafe_b64encode(digest))
        # A key of its own, so nothing that was encrypted can pass as a signature.
        self._signing_key = hmac.digest(digest, b"ragitup signature", "sha256")

    def encrypt(self, text: str) -> bytes:
        return self._fernet.encrypt(text.encode())

    def decrypt(self, data: bytes) -> str:
        try:
            return self._fernet.decrypt(data).decode()
        except InvalidToken as error:
            raise DecryptError from error

    def sign(self, data: bytes) -> bytes:
        return hmac.digest(self._signing_key, data, "sha256")

    def is_signed(self, data: bytes, signature: bytes) -> bool:
        return hmac.compare_digest(self.sign(data), signature)


def masked(secret: str) -> str:
    """Return enough of a secret to recognize it, or "" if there is none."""
    if not secret:
        return ""
    return f"{secret[:4]}********{secret[-4:]}" if len(secret) >= 16 else "********"


def open_vault(secret: str | None, data_dir: Path) -> Vault:
    """Use the configured secret, or one that is created on first start and kept in data_dir."""
    if secret is None:
        return Vault(_saved_secret(data_dir / "secret.key"))
    # The secret is hashed only once, so it must be long and random, not a password.
    if len(secret) < MIN_KEY_LENGTH:
        raise ValueError(f"RAGITUP_SECRET_KEY must have at least {MIN_KEY_LENGTH} characters.")
    return Vault(secret)


def _saved_secret(path: Path) -> str:
    if not path.exists():
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as file:
            file.write(secrets.token_urlsafe(32))
    return path.read_text()
