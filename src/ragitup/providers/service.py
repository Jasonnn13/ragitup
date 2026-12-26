import ipaddress
import re
import socket
import sqlite3

import httpx
from pydantic import BaseModel

from ragitup.crypto import Vault
from ragitup.forms import FormError, valid_name
from ragitup.providers import store
from ragitup.providers.catalog import PROVIDERS
from ragitup.providers.client import ProviderError
from ragitup.providers.models import LABELS, Models, open_client, read_key

MAX_URL = 2000
MAX_MODEL = 200
REQUIRED = {"llm", "embedding"}
# Where cloud machines read their own credentials. The usual one, 169.254.169.254, is link-local.
_METADATA = {ipaddress.ip_address("fd00:ec2::254"), ipaddress.ip_address("100.100.100.200")}
# Wraps an IPv4 address. Some networks reach every IPv4 server this way, so look inside it.
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


class ConnectionForm(BaseModel):
    name: str = ""
    api_key: str = ""
    base_url: str = ""


def new_form(db: sqlite3.Connection, kind: str) -> ConnectionForm:
    """Suggest a name that is not taken yet."""
    provider = PROVIDERS[kind]
    taken = {row["name"].lower() for row in store.list_connections(db)}
    name, number = provider.label, 1
    while name.lower() in taken:
        number += 1
        name = f"{provider.label} {number}"
    return ConnectionForm(name=name, base_url=provider.base_url)


def save_connection(
    db: sqlite3.Connection,
    vault: Vault,
    http: httpx.Client,
    kind: str,
    saved: sqlite3.Row | None,
    form: ConnectionForm,
) -> None:
    """Check a new or changed connection with its provider, then save it."""
    name = valid_name(form.name)
    base_url = _valid_url(form.base_url)
    api_key = form.api_key.strip()
    if api_key and not re.fullmatch(r"[!-~]+", api_key):
        raise FormError("Enter the API key exactly as the provider shows it, without spaces.")
    encrypted = saved["api_key_encrypted"] if saved else None
    moved = saved is not None and base_url != saved["base_url"]
    if moved and encrypted is not None and not api_key:
        # Otherwise a changed address could be used to read the saved key.
        raise FormError("Enter the API key again, because the address has changed.")
    if not api_key and encrypted is None and PROVIDERS[kind].needs_key:
        raise FormError("Enter the API key.")
    if api_key or moved or saved is None:
        PROVIDERS[kind].client(http, name, base_url, api_key).check()
        encrypted = vault.encrypt(api_key) if api_key else None
    try:
        if saved is None:
            store.add_connection(db, kind, name, base_url, encrypted)
        else:
            store.update_connection(db, saved["id"], name, base_url, encrypted)
    except sqlite3.IntegrityError as error:
        raise FormError("There is already a connection with this name.") from error


def test_connection(connection: sqlite3.Row, vault: Vault, http: httpx.Client) -> None:
    open_client(connection, vault, http).check()


def delete_connection(db: sqlite3.Connection, connection: sqlite3.Row) -> None:
    if uses := store.list_uses(db, connection["id"]):
        raise FormError(
            f"This connection is still used by {', '.join(uses)}."
            " Choose other models there or delete them first."
        )
    store.delete_connection(db, connection["id"])


def masked_key(connection: sqlite3.Row, vault: Vault) -> str:
    """Return enough of the key to recognize it, or "" if there is none."""
    try:
        key = read_key(connection, vault)
    except ProviderError:
        return "cannot be read"
    if not key:
        return ""
    return f"{key[:4]}********{key[-4:]}" if len(key) >= 16 else "********"


def add_model(db: sqlite3.Connection, connection: sqlite3.Row, model_type: str, model: str) -> None:
    """Offer a model that the provider does not list."""
    model = model.strip()
    if model_type not in LABELS or not re.fullmatch(rf"[!-~]{{1,{MAX_MODEL}}}", model):
        raise FormError("Enter the model's name exactly as the provider writes it, without spaces.")
    store.add_model(db, connection["id"], model_type, model)


def open_saved(db: sqlite3.Connection, vault: Vault, http: httpx.Client) -> Models:
    return Models(db, vault, http)


def choose_default_models(db: sqlite3.Connection, models: Models, chosen: dict[str, str]) -> None:
    checked = _without_empty(chosen)
    saved = store.get_default_models(db)
    for model_type, model in checked.items():
        # A saved model is not checked again, so one provider can be down while another changes.
        if model != saved.get(model_type):
            models.require(model_type, model)
    store.save_default_models(db, checked)


def try_models(models: Models, chosen: dict[str, str]) -> dict[str, str]:
    """Send each chosen model a small request. Return the problems; "" means that it works."""
    problems = {}
    for model_type, model in _without_empty(chosen).items():
        try:
            if model_type == "llm":
                list(models.chat(model, [{"role": "user", "content": "Say OK."}], {}))
            elif model_type == "embedding":
                models.embed(model, ["OK"], "query")
            else:
                models.rerank(model, "OK", ["OK"])
            problems[model_type] = ""
        except ProviderError as error:
            problems[model_type] = str(error)
    return problems


def _without_empty(chosen: dict[str, str]) -> dict[str, str]:
    for model_type in REQUIRED:
        if not chosen[model_type].strip():
            raise FormError(f"Choose a model for “{LABELS[model_type]}”.")
    return {model_type: model.strip() for model_type, model in chosen.items() if model.strip()}


def _valid_url(text: str) -> str:
    """Private addresses are allowed, because model servers often run on the same machine."""
    text = text.strip().rstrip("/")
    problem = FormError("Enter an address such as https://models.example.com/v1.")
    if len(text) > MAX_URL or not re.fullmatch(r"https?://[!-~]+", text):
        raise problem
    try:
        url = httpx.URL(text)
    except httpx.InvalidURL as error:
        raise problem from error
    if not url.host or url.userinfo or "?" in text or "#" in text:
        raise problem
    try:
        # Not url.host, which can lead Python to another server than the one httpx connects to.
        addresses = _look_up(url.raw_host.decode("ascii"))
    except UnicodeError as error:
        raise problem from error
    if any(_is_forbidden(address) for address in addresses):
        raise FormError("This address cannot be used for a model server.")
    return text


def _look_up(host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    # shortcut: checked when saving, not for each request, so a name that later leads elsewhere
    # is not noticed. Pin the IP as in sources/network.py when others than the admin can save one.
    try:
        found = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return []  # The connection test that follows explains it.
    return [ipaddress.ip_address(str(entry[4][0]).partition("%")[0]) for entry in found]


def _is_forbidden(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address):
        if address in _NAT64:
            address = ipaddress.IPv4Address(address.packed[-4:])
        else:
            address = address.ipv4_mapped or address.sixtofour or address
    return (
        address.is_link_local
        or address.is_multicast
        or address.is_unspecified
        or address in _METADATA
    )
