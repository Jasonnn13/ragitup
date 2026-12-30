import re
from io import BytesIO

import httpx
import psycopg
from PIL import Image
from pydantic import BaseModel

from ragitup.addresses import valid_address
from ragitup.crypto import Vault, masked
from ragitup.db import Connection, Row
from ragitup.forms import FormError, valid_name
from ragitup.providers import store
from ragitup.providers.catalog import PROVIDERS
from ragitup.providers.client import ProviderError
from ragitup.providers.models import LABELS, Models, open_client, read_key

MAX_MODEL = 200
REQUIRED = {"llm", "embedding"}


class ConnectionForm(BaseModel):
    name: str = ""
    api_key: str = ""
    base_url: str = ""


def new_form(db: Connection, kind: str) -> ConnectionForm:
    """Suggest a name that is not taken yet."""
    provider = PROVIDERS[kind]
    taken = {row["name"].lower() for row in store.list_connections(db)}
    name, number = provider.label, 1
    while name.lower() in taken:
        number += 1
        name = f"{provider.label} {number}"
    return ConnectionForm(name=name, base_url=provider.base_url)


def save_connection(
    db: Connection,
    vault: Vault,
    http: httpx.Client,
    kind: str,
    saved: Row | None,
    form: ConnectionForm,
) -> None:
    """Check a new or changed connection with its provider, then save it."""
    name = valid_name(form.name)
    base_url = valid_address(form.base_url, example="https://models.example.com/v1")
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
    except psycopg.IntegrityError as error:
        raise FormError("There is already a connection with this name.") from error


def test_connection(connection: Row, vault: Vault, http: httpx.Client) -> None:
    open_client(connection, vault, http).check()


def delete_connection(db: Connection, account: Row, connection: Row) -> None:
    if uses := store.list_uses(db, connection["id"], account["id"]):
        raise FormError(
            f"This connection is still used by {', '.join(uses)}."
            " Choose other models there or delete them first."
        )
    store.delete_connection(db, connection["id"])


def masked_key(connection: Row, vault: Vault) -> str:
    """Return enough of the key to recognize it, or "" if there is none."""
    try:
        key = read_key(connection, vault)
    except ProviderError:
        return "cannot be read"
    return masked(key)


def add_model(db: Connection, connection: Row, model_type: str, model: str) -> None:
    """Offer a model that the provider does not list."""
    model = model.strip()
    if model_type not in LABELS or not re.fullmatch(rf"[!-~]{{1,{MAX_MODEL}}}", model):
        raise FormError("Enter the model's name exactly as the provider writes it, without spaces.")
    store.add_model(db, connection["id"], model_type, model)


def open_saved(db: Connection, vault: Vault, http: httpx.Client) -> Models:
    return Models(db, vault, http)


def choose_default_models(db: Connection, models: Models, chosen: dict[str, str]) -> None:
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
            elif model_type == "rerank":
                models.rerank(model, "OK", ["OK"])
            else:
                _try_picture(models, model)
            problems[model_type] = ""
        except ProviderError as error:
            problems[model_type] = str(error)
    return problems


def _try_picture(models: Models, model: str) -> None:
    """Show the model a red square, because some answer without saying that they see nothing."""
    picture = BytesIO()
    Image.new("RGB", (64, 64), "red").save(picture, "JPEG")
    request = "Which color fills this picture? Reply with one English word."
    reply = "".join(models.look(model, "You describe pictures.", request, picture.getvalue()))
    if "red" not in reply.lower():
        raise ProviderError("The model answered, but did not see the test picture.")


def _without_empty(chosen: dict[str, str]) -> dict[str, str]:
    for model_type in REQUIRED:
        if not chosen[model_type].strip():
            raise FormError(f"Choose a model for “{LABELS[model_type]}”.")
    return {model_type: model.strip() for model_type, model in chosen.items() if model.strip()}
