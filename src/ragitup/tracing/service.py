import re
import sqlite3

import httpx
from pydantic import BaseModel

from ragitup.addresses import valid_address
from ragitup.crypto import DecryptError, Vault, masked
from ragitup.forms import FormError
from ragitup.tracing import store
from ragitup.tracing.langfuse import Langfuse, LangfuseError

DEFAULT_HOST = "https://cloud.langfuse.com"


class LangfuseForm(BaseModel):
    host: str = DEFAULT_HOST
    public_key: str = ""
    secret_key: str = ""


def save(db: sqlite3.Connection, vault: Vault, http: httpx.Client, form: LangfuseForm) -> None:
    """Check the keys with Langfuse, then save them. An empty secret key keeps the saved one."""
    host = valid_address(form.host, example=DEFAULT_HOST)
    public_key, secret_key = form.public_key.strip(), form.secret_key.strip()
    saved = store.get_settings(db)
    if not secret_key and saved is not None:
        if host != saved["host"]:
            # Otherwise a changed address could be used to read the saved key.
            raise FormError("Enter the secret key again, because the address has changed.")
        secret_key = _secret_key(saved, vault)
    for label, key in (("public", public_key), ("secret", secret_key)):
        if not re.fullmatch(r"[!-~]{1,500}", key):
            raise FormError(f"Enter the {label} key exactly as Langfuse shows it, without spaces.")
    Langfuse(http, host, public_key, secret_key).project()
    store.save_settings(db, host, public_key, vault.encrypt(secret_key))


def open_langfuse(settings: sqlite3.Row, vault: Vault, http: httpx.Client) -> Langfuse:
    return Langfuse(http, settings["host"], settings["public_key"], _secret_key(settings, vault))


def masked_secret(settings: sqlite3.Row, vault: Vault) -> str:
    try:
        return masked(_secret_key(settings, vault))
    except LangfuseError:
        return "cannot be read"


def _secret_key(settings: sqlite3.Row, vault: Vault) -> str:
    try:
        return vault.decrypt(settings["secret_key_encrypted"])
    except DecryptError as error:
        raise LangfuseError(
            "The saved secret key can no longer be read, because RagItUp's own secret key has"
            " changed. Enter the secret key again."
        ) from error
