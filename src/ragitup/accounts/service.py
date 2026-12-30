import hashlib
import secrets
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from ragitup.accounts import store
from ragitup.db import Connection, Row

SESSION_SECONDS = 14 * 24 * 60 * 60
LINK_DAYS = 3
MIN_PASSWORD = 12
MAX_PASSWORD = 256
MAX_USERNAME = 64
MAX_FAILURES = 5
PAUSE_SECONDS = 30
# Checking a password takes so long that nobody can push a name off this list to try it again.
MAX_NAMES = 10_000

_hasher = PasswordHasher()
# Checked when the username is unknown, so the response time does not reveal which names exist.
_UNKNOWN_ACCOUNT_HASH = _hasher.hash(secrets.token_hex())


class AccountError(Exception):
    """A problem the visitor can fix. The message is shown on the page."""


class SignInGuard:
    """Slows down password guessing: one check at a time, and a pause after repeated failures.

    Failures count for a username, because Docker hides the visitors' addresses. Names that do
    not exist are treated the same, so a pause does not reveal which ones do.
    """

    def __init__(self) -> None:
        self.lock = threading.Lock()
        # The number of failures of each name, and until when it is paused.
        self._names: dict[str, tuple[int, float]] = {}

    def check(self, username: str) -> None:
        _, paused_until = self._names.get(_key(username), (0, 0.0))
        if time.monotonic() < paused_until:
            raise AccountError(
                f"Too many failed attempts. Wait {PAUSE_SECONDS} seconds, then try again."
            )

    def add_failure(self, username: str) -> None:
        failures, _ = self._names.pop(_key(username), (0, 0.0))
        if failures + 1 >= MAX_FAILURES:
            self._names[_key(username)] = 0, time.monotonic() + PAUSE_SECONDS
        else:
            self._names[_key(username)] = failures + 1, 0.0
        if len(self._names) > MAX_NAMES:
            del self._names[next(iter(self._names))]

    def forget(self, username: str) -> None:
        self._names.pop(_key(username), None)


def _key(username: str) -> str:
    return username.strip()[:MAX_USERNAME].lower()


def create_admin(db: Connection, username: str, password: str) -> str | None:
    """Create the first account and return a session token, or None if an account exists."""
    username = _valid_username(username)
    account_id = store.add_first_account(db, username, _new_hash(password))
    return None if account_id is None else _start_session(db, account_id)


def add_account(db: Connection, username: str, is_admin: bool) -> int:
    """Add an account that nobody can use before its link was opened."""
    account_id = store.add_account(db, _valid_username(username), is_admin)
    if account_id is None:
        raise AccountError("There is already an account with this username.")
    return account_id


def create_link(db: Connection, account_id: int) -> str:
    """Return the token of a new link, which ends the one before."""
    token = secrets.token_urlsafe(32)
    store.save_link(db, account_id, _hash(token), int(time.time()) + LINK_DAYS * 24 * 60 * 60)
    return token


def link_account(db: Connection, token: str) -> Row:
    account = store.find_link(db, _hash(token), int(time.time()))
    if account is None:
        raise AccountError("This link does not work any more. Ask an admin for a new one.")
    return account


def use_link(db: Connection, token: str, password: str) -> str:
    """Set the password of the account that a link is for, and return a session token."""
    link_account(db, token)
    password_hash = _new_hash(password)
    with db.transaction():
        # Two requests with the same link cannot both get past this.
        store.lock_accounts(db)
        account_id = link_account(db, token)["id"]
        return _replace_password(db, account_id, password_hash)


def change_password(
    db: Connection, guard: SignInGuard, account: Row, current: str, new: str
) -> str:
    """Set a new password, sign out everywhere else and return a new session token."""
    if _check_password(db, guard, account["username"], current) is None:
        raise AccountError("The current password is not correct.")
    password_hash = _new_hash(new)
    with db.transaction():
        return _replace_password(db, account["id"], password_hash)


def set_admin(db: Connection, account_id: int, is_admin: bool) -> None:
    with _with_an_admin(db):
        store.set_admin(db, account_id, is_admin)


def set_disabled(db: Connection, account_id: int, disabled: bool) -> None:
    with _with_an_admin(db):
        store.set_disabled(db, account_id, disabled)
        if disabled:
            store.delete_access(db, account_id)


def delete_account(db: Connection, account_id: int) -> None:
    with _with_an_admin(db):
        store.delete_account(db, account_id)


@contextmanager
def _with_an_admin(db: Connection) -> Iterator[None]:
    """Undo a change if it leaves nobody who can manage the accounts."""
    with db.transaction():
        store.lock_accounts(db)
        yield
        if not store.admin_exists(db):
            raise AccountError(
                "This is the only admin who can sign in. Make someone else an admin first."
            )


def sign_in(db: Connection, guard: SignInGuard, username: str, password: str) -> str:
    """Check the password and return a new session token."""
    account = _check_password(db, guard, username, password)
    if account is None:
        raise AccountError("The username or password is not correct.")
    if account["disabled"]:
        raise AccountError("This account is turned off. Ask an admin to turn it on again.")
    return _start_session(db, account["id"])


def _check_password(db: Connection, guard: SignInGuard, username: str, password: str) -> Row | None:
    with guard.lock:
        guard.check(username)
        account = store.find_account(db, username.strip())
        # An account that nobody has used yet has no password.
        known = account["password_hash"] if account else None
        try:
            _hasher.verify(known or _UNKNOWN_ACCOUNT_HASH, password[: MAX_PASSWORD + 1])
        except VerifyMismatchError:
            guard.add_failure(username)
            return None
        guard.forget(username)
    return account if known else None


def _valid_username(username: str) -> str:
    username = username.strip()
    if not username or len(username) > MAX_USERNAME or not username.isprintable():
        raise AccountError(f"Enter a username of 1 to {MAX_USERNAME} characters.")
    return username


def _new_hash(password: str) -> str:
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise AccountError(f"Use a password of at least {MIN_PASSWORD} characters.")
    return _hasher.hash(password)


def _replace_password(db: Connection, account_id: int, password_hash: str) -> str:
    store.set_password(db, account_id, password_hash)
    store.delete_access(db, account_id)
    return _start_session(db, account_id)


def _start_session(db: Connection, account_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    store.add_session(db, _hash(token), account_id, now, now + SESSION_SECONDS)
    return token


def signed_in_account(db: Connection, token: str | None) -> Row | None:
    return store.session_account(db, _hash(token), int(time.time())) if token else None


def sign_out(db: Connection, token: str) -> None:
    store.delete_session(db, _hash(token))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
