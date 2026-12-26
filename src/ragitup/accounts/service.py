import hashlib
import secrets
import sqlite3
import time

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from ragitup.accounts import store

SESSION_SECONDS = 14 * 24 * 60 * 60
MIN_PASSWORD = 12
MAX_PASSWORD = 256
MAX_USERNAME = 64

_hasher = PasswordHasher()
# Checked when the username is unknown, so the response time does not reveal which names exist.
_UNKNOWN_ACCOUNT_HASH = _hasher.hash(secrets.token_hex())


class AccountError(Exception):
    """A problem the visitor can fix. The message is shown on the page."""


def create_admin(db: sqlite3.Connection, username: str, password: str) -> bool:
    """Create the admin account. Return False if an account already exists."""
    username = username.strip()
    if not username or len(username) > MAX_USERNAME:
        raise AccountError(f"Enter a username of 1 to {MAX_USERNAME} characters.")
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise AccountError(f"Use a password of at least {MIN_PASSWORD} characters.")
    return store.add_first_account(db, username, _hasher.hash(password))


def sign_in(db: sqlite3.Connection, username: str, password: str) -> str:
    """Check the password and return a new session token."""
    account = store.find_account(db, username.strip())
    password_hash = account["password_hash"] if account else _UNKNOWN_ACCOUNT_HASH
    try:
        _hasher.verify(password_hash, password[: MAX_PASSWORD + 1])
    except VerifyMismatchError:
        account = None
    if account is None:
        raise AccountError("The username or password is not correct.")
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    store.add_session(db, _hash(token), account["id"], now, now + SESSION_SECONDS)
    return token


def signed_in_username(db: sqlite3.Connection, token: str | None) -> str | None:
    return store.session_username(db, _hash(token), int(time.time())) if token else None


def sign_out(db: sqlite3.Connection, token: str) -> None:
    store.delete_session(db, _hash(token))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
