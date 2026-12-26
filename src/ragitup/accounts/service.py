import hashlib
import secrets
import sqlite3
import threading
import time

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from ragitup.accounts import store

SESSION_SECONDS = 14 * 24 * 60 * 60
MIN_PASSWORD = 12
MAX_PASSWORD = 256
MAX_USERNAME = 64
MAX_FAILURES = 5
PAUSE_SECONDS = 30

_hasher = PasswordHasher()
# Checked when the username is unknown, so the response time does not reveal which names exist.
_UNKNOWN_ACCOUNT_HASH = _hasher.hash(secrets.token_hex())


class AccountError(Exception):
    """A problem the visitor can fix. The message is shown on the page."""


class SignInGuard:
    """Slows down password guessing: one check at a time, and a pause after repeated failures.

    It counts all sign-ins together, because there is only one account and Docker hides
    the visitors' addresses. People who are already signed in are not affected.
    """

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.failures = 0
        self.paused_until = 0.0


def create_admin(db: sqlite3.Connection, username: str, password: str) -> str | None:
    """Create the admin account and return a session token, or None if an account exists."""
    username = username.strip()
    if not username or len(username) > MAX_USERNAME:
        raise AccountError(f"Enter a username of 1 to {MAX_USERNAME} characters.")
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise AccountError(f"Use a password of at least {MIN_PASSWORD} characters.")
    account_id = store.add_first_account(db, username, _hasher.hash(password))
    return None if account_id is None else _start_session(db, account_id)


def sign_in(db: sqlite3.Connection, guard: SignInGuard, username: str, password: str) -> str:
    """Check the password and return a new session token."""
    with guard.lock:
        if time.monotonic() < guard.paused_until:
            raise AccountError(
                f"Too many failed attempts. Wait {PAUSE_SECONDS} seconds, then try again."
            )
        account_id = _check_password(db, username, password)
        if account_id is None:
            guard.failures += 1
            if guard.failures >= MAX_FAILURES:
                guard.paused_until = time.monotonic() + PAUSE_SECONDS
                guard.failures = 0
            raise AccountError("The username or password is not correct.")
        guard.failures = 0
    return _start_session(db, account_id)


def _check_password(db: sqlite3.Connection, username: str, password: str) -> int | None:
    account = store.find_account(db, username.strip())
    password_hash = account["password_hash"] if account else _UNKNOWN_ACCOUNT_HASH
    try:
        _hasher.verify(password_hash, password[: MAX_PASSWORD + 1])
    except VerifyMismatchError:
        return None
    return account["id"] if account else None


def _start_session(db: sqlite3.Connection, account_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    store.add_session(db, _hash(token), account_id, now, now + SESSION_SECONDS)
    return token


def signed_in_username(db: sqlite3.Connection, token: str | None) -> str | None:
    return store.session_username(db, _hash(token), int(time.time())) if token else None


def sign_out(db: sqlite3.Connection, token: str) -> None:
    store.delete_session(db, _hash(token))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
