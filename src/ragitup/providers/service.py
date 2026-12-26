import re
import sqlite3

import httpx

from ragitup.crypto import DecryptError, Vault
from ragitup.providers import store
from ragitup.providers.openrouter import Model, OpenRouter, ProviderError

MAX_NAME = 64
LABELS = {"llm": "Answer model", "embedding": "Search model", "rerank": "Ranking model"}
REQUIRED = {"llm", "embedding"}


def connect(
    db: sqlite3.Connection, vault: Vault, client: httpx.Client, name: str, api_key: str
) -> None:
    """Check the key with OpenRouter and save the connection. An empty key keeps the saved one."""
    name = name.strip()
    if not name or len(name) > MAX_NAME:
        raise ProviderError(f"Enter a name of 1 to {MAX_NAME} characters.")
    api_key = api_key.strip()
    provider = store.get_provider(db)
    if not api_key and provider is not None:
        store.save_provider(db, name, provider["api_key_encrypted"])
        return
    if not re.fullmatch(r"[!-~]+", api_key):
        raise ProviderError("Enter the API key exactly as OpenRouter shows it, without spaces.")
    OpenRouter(client, api_key).check_key()
    store.save_provider(db, name, vault.encrypt(api_key))


def open_saved(db: sqlite3.Connection, vault: Vault, client: httpx.Client) -> OpenRouter:
    provider = store.get_provider(db)
    if provider is None:
        raise ProviderError("Connect OpenRouter first.")
    try:
        api_key = vault.decrypt(provider["api_key_encrypted"])
    except DecryptError as error:
        raise ProviderError(
            "The saved API key can no longer be read, because RagItUp's secret key has changed."
            " Enter the API key again."
        ) from error
    return OpenRouter(client, api_key)


def list_models(router: OpenRouter) -> dict[str, list[Model]]:
    return {model_type: router.list_models(model_type) for model_type in LABELS}


def choose_default_models(
    db: sqlite3.Connection, available: dict[str, list[Model]], chosen: dict[str, str]
) -> None:
    provider = store.get_provider(db)
    if provider is None:
        raise ProviderError("Connect OpenRouter first.")
    store.save_default_models(db, provider["id"], _checked(available, chosen))


def try_models(
    router: OpenRouter, available: dict[str, list[Model]], chosen: dict[str, str]
) -> dict[str, str]:
    """Send each chosen model a small request. Return the problems; "" means that it works."""
    problems = {}
    for model_type, model in _checked(available, chosen).items():
        try:
            if model_type == "llm":
                list(router.chat(model, [{"role": "user", "content": "Say OK."}], {}))
            elif model_type == "embedding":
                router.embed(model, ["OK"], "query")
            else:
                router.rerank(model, "OK", ["OK"])
            problems[model_type] = ""
        except ProviderError as error:
            problems[model_type] = str(error)
    return problems


def _checked(available: dict[str, list[Model]], chosen: dict[str, str]) -> dict[str, str]:
    """Return the chosen models without the empty ones, if OpenRouter offers them all."""
    models = {}
    for model_type, label in LABELS.items():
        model = chosen[model_type].strip()
        if not model and model_type in REQUIRED:
            raise ProviderError(f"Choose a model for “{label}”.")
        if model and model not in {item.id for item in available[model_type]}:
            raise ProviderError(f"“{model}” is not in OpenRouter's list for “{label}”.")
        if model:
            models[model_type] = model
    return models
