import hashlib
import re
import secrets
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from ragitup.accounts import store
from ragitup.audit import record
from ragitup.db import Connection, Row
from ragitup.sharing import count_owned, hand_over

SESSION_SECONDS = 14 * 24 * 60 * 60
LINK_DAYS = 3
MIN_PASSWORD = 12
MAX_PASSWORD = 256
MAX_USERNAME = 64
MAX_FAILURES = 5
PAUSE_SECONDS = 30
# Checking a password takes so long that nobody can push a name off this list to try it again.
MAX_NAMES = 10_000
# What the most common passwords are made of. Most of them are shorter than MIN_PASSWORD.
COMMON_PASSWORDS = frozenset(
    [
        "admin",
        "administrator",
        "baseball",
        "batman",
        "changeme",
        "charlie",
        "computer",
        "default",
        "dragon",
        "football",
        "guest",
        "hello",
        "iloveyou",
        "letmein",
        "login",
        "master",
        "michael",
        "monkey",
        "password",
        "passwords",
        "passwort",
        "princess",
        "qazwsx",
        "qazwsxedc",
        "ragitup",
        "root",
        "secret",
        "shadow",
        "starwars",
        "sunshine",
        "superman",
        "superuser",
        "test",
        "trustnoone",
        "user",
        "welcome",
        "whatever",
    ]
)
KEYBOARD = (
    "abcdefghijklmnopqrstuvwxyz",
    "qwertyuiopasdfghjklzxcvbnm",
    "qwertzuiopasdfghjklyxcvbnm",
)
WRONG_SIGN_IN = "The username or password is not correct."

_hasher = PasswordHasher()
# Checked when the username is unknown, so the response time does not reveal which names exist.
_UNKNOWN_ACCOUNT_HASH = _hasher.hash(secrets.token_hex())


class AccountError(Exception):
    """A problem the visitor can fix. The message is shown on the page."""


class SignInGuard:
    """Slows down password guessing: one check at a time, and a pause after repeated failures.

    Failures count for an account, because Docker hides the visitors' addresses. Names that do
    not exist are treated the same, so a pause does not reveal which ones do.
    """

    def __init__(self) -> None:
        self.lock = threading.Lock()
        # The number of failures of each account ID or unknown name, and until when it is paused.
        self._names: dict[int | str, tuple[int, float]] = {}

    def check(self, name: int | str) -> None:
        _, paused_until = self._names.get(name, (0, 0.0))
        if time.monotonic() < paused_until:
            raise AccountError(
                f"Too many failed attempts. Wait {PAUSE_SECONDS} seconds, then try again."
            )

    def add_failure(self, name: int | str) -> None:
        failures, _ = self._names.pop(name, (0, 0.0))
        if failures + 1 >= MAX_FAILURES:
            self._names[name] = 0, time.monotonic() + PAUSE_SECONDS
        else:
            self._names[name] = failures + 1, 0.0
        if len(self._names) > MAX_NAMES:
            del self._names[next(iter(self._names))]

    def forget(self, name: int | str) -> None:
        self._names.pop(name, None)


def create_admin(db: Connection, username: str, password: str) -> str | None:
    """Create the first account and return a session token, or None if an account exists."""
    username = _valid_username(username)
    account_id = store.add_first_account(db, username, _new_hash(username, password))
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
    password_hash = _new_hash(link_account(db, token)["username"], password)
    with db.transaction():
        # Two requests with the same link cannot both get past this.
        store.lock_accounts(db)
        account_id = link_account(db, token)["id"]
        return _replace_password(db, account_id, password_hash)


def change_password(
    db: Connection, guard: SignInGuard, account: Row, current: str, new: str
) -> str:
    """Set a new password, sign out everywhere else and return a new session token."""
    checked = _check_password(db, guard, account["username"], current)
    if checked is None:
        raise AccountError("The current password is not correct.")
    password_hash = _new_hash(account["username"], new)
    with _unchanged(db, account["username"], checked):
        return _replace_password(db, account["id"], password_hash)


def set_admin(db: Connection, account_id: int, is_admin: bool) -> None:
    with _with_an_admin(db):
        store.set_admin(db, account_id, is_admin)


def set_disabled(db: Connection, account_id: int, disabled: bool) -> None:
    with _with_an_admin(db):
        store.set_disabled(db, account_id, disabled)
        if disabled:
            store.delete_access(db, account_id)


def delete_account(db: Connection, account_id: int, heir_id: int) -> None:
    """Delete an account and give its knowledge bases and assistants to someone else."""
    with _with_an_admin(db):
        if any(count_owned(db, account_id).values()):
            if heir_id not in [heir["id"] for heir in heirs(db, account_id)]:
                raise AccountError("Choose who gets the knowledge bases and assistants.")
            hand_over(db, account_id, heir_id)
        store.delete_account(db, account_id)


def heirs(db: Connection, account_id: int) -> list[Row]:
    """Return everyone who can become the owner of what this account owns."""
    return [
        account
        for account in store.list_accounts(db)
        if account["id"] != account_id and not account["disabled"]
    ]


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
    username = username.strip()
    account = _check_password(db, guard, username, password) if _is_username(username) else None
    if account is None:
        raise AccountError(WRONG_SIGN_IN)
    with _unchanged(db, username, account):
        return _start_session(db, account["id"])


@contextmanager
def _unchanged(db: Connection, username: str, checked: Row) -> Iterator[None]:
    """Refuse if an admin or a new password ended this access while the password was checked."""
    with db.transaction():
        store.lock_accounts(db)
        account = store.find_account(db, username)
        if account is None or account["password_hash"] != checked["password_hash"]:
            raise AccountError(WRONG_SIGN_IN)
        if account["disabled"]:
            raise AccountError("This account is turned off. Ask an admin to turn it on again.")
        yield


def _check_password(db: Connection, guard: SignInGuard, username: str, password: str) -> Row | None:
    with guard.lock:
        account = store.find_account(db, username)
        # The ID, so that every way to write a name counts as the same account.
        name = account["id"] if account else username.lower()
        account_id = account["id"] if account else None
        try:
            guard.check(name)
        except AccountError:
            record("sign_in_paused", suspicious=True, account=account_id)
            raise
        # An account that nobody has used yet has no password.
        known = account["password_hash"] if account else None
        try:
            _hasher.verify(known or _UNKNOWN_ACCOUNT_HASH, password[: MAX_PASSWORD + 1])
        except VerifyMismatchError:
            guard.add_failure(name)
            # Not the name that was typed, which can be a password in the wrong field.
            record("sign_in_failed", suspicious=True, account=account_id)
            return None
        guard.forget(name)
    return account if known else None


def _valid_username(username: str) -> str:
    username = username.strip()
    if not _is_username(username):
        raise AccountError(f"Enter a username of 1 to {MAX_USERNAME} characters.")
    return username


def _is_username(username: str) -> bool:
    return 0 < len(username) <= MAX_USERNAME and username.isprintable()


def _new_hash(username: str, password: str) -> str:
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise AccountError(f"Use a password of at least {MIN_PASSWORD} characters.")
    if _is_easy_to_guess(username, password):
        raise AccountError(
            "This password is easy to guess. Use a few words that do not belong together."
        )
    return _hasher.hash(password)


def _is_easy_to_guess(username: str, password: str) -> bool:
    """Look at the letters only, because people add digits and symbols to a word in few ways."""
    letters = re.sub(r"[\W\d_]", "", password.lower())
    if repeated := re.fullmatch(r"(.+?)\1+", letters):
        letters = repeated[1]
    return (
        len(set(password)) < 5
        or letters in COMMON_PASSWORDS
        or letters == re.sub(r"[\W\d_]", "", username.lower())
        # Also without any letters.
        or any(letters in row for row in KEYBOARD)
    )


def _replace_password(db: Connection, account_id: int, password_hash: str) -> str:
    store.set_password(db, account_id, password_hash)
    store.delete_access(db, account_id)
    return _start_session(db, account_id)


def _start_session(db: Connection, account_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    store.add_session(db, _hash(token), account_id, now, now + SESSION_SECONDS)
    record("sign_in", account=account_id)
    return token


def signed_in_account(db: Connection, token: str | None) -> Row | None:
    return store.session_account(db, _hash(token), int(time.time())) if token else None


def sign_out(db: Connection, token: str) -> None:
    store.delete_session(db, _hash(token))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
