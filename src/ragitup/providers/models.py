"""Sends each request to the connection that offers the model.

A model is named everywhere as "connection ID:model", for example "1:openrouter/free".
"""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import httpx

from ragitup.crypto import DecryptError, Vault
from ragitup.db import Connection, Row
from ragitup.providers import store
from ragitup.providers.catalog import PROVIDERS
from ragitup.providers.client import MODEL_TYPES, Client, Messages, Model, ProviderError, Tokens

LABELS = {
    "llm": "Answer model",
    "embedding": "Embedding model",
    "rerank": "Ranking model",
    "picture": "Picture model",
}


@dataclass(frozen=True)
class Group:
    """Models of one connection, as one group in a list on a page."""

    label: str
    models: list[Model]


class Models:
    """The models of all connections."""

    def __init__(self, db: Connection, vault: Vault, http: httpx.Client) -> None:
        # Read here, because the lists are loaded in other threads.
        self._connections = {str(row["id"]): row for row in store.list_connections(db)}
        if not self._connections:
            raise ProviderError("Connect a model provider first.")
        self._added = store.list_added_models(db)
        self._vault = vault
        self._http = http
        self._lists: dict[int, tuple[dict[str, list[Model]], str]] = {}

    def embed(self, ref: str, texts: list[str], input_type: str) -> list[list[float]]:
        client, model = self._find(ref)
        return client.embed(model, texts, input_type)

    def rerank(self, ref: str, question: str, texts: list[str]) -> list[float]:
        client, model = self._find(ref)
        return client.rerank(model, question, texts)

    def chat(
        self,
        ref: str,
        messages: Messages,
        options: dict[str, float],
        tokens: Tokens | None = None,
    ) -> Iterator[str]:
        client, model = self._find(ref)
        return client.chat(model, messages, options, tokens)

    def look(self, ref: str, instructions: str, text: str, picture: bytes) -> Iterator[str]:
        client, model = self._find(ref)
        return client.look(model, instructions, text, picture)

    def require(self, model_type: str, ref: str) -> None:
        """Raise ProviderError unless this model is offered."""
        connection, model = self._split(ref)
        listed, problem = self._list(connection)
        if model not in {item.id for item in listed[model_type]}:
            raise ProviderError(
                problem
                or f"“{model}” is not in the list of “{connection['name']}”"
                f" for “{LABELS[model_type]}”."
            )

    def of_connection(self, connection_id: int) -> tuple[dict[str, list[Model]], str]:
        """Return the models of one connection, and why it could not be asked, if so."""
        return self._list(self._connections[str(connection_id)])

    def offered(self) -> tuple[dict[str, list[Group]], list[str]]:
        """Return the models of each type, and why some connections could not be asked."""
        groups: dict[str, list[Group]] = {model_type: [] for model_type in MODEL_TYPES}
        problems = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            for connection, (listed, problem) in zip(
                self._connections.values(),
                pool.map(self._list, self._connections.values()),
                strict=True,
            ):
                if problem:
                    problems.append(problem)
                for model_type, models in listed.items():
                    groups[model_type] += _groups(connection, models)
        return groups, problems

    def _list(self, connection: Row) -> tuple[dict[str, list[Model]], str]:
        """Return the models of a connection, and why it could not be asked, if so."""
        if connection["id"] in self._lists:
            return self._lists[connection["id"]]
        listed: dict[str, list[Model]] = {model_type: [] for model_type in MODEL_TYPES}
        problem = ""
        try:
            listed = open_client(connection, self._vault, self._http).list_models()
            # Most providers do not say it. The test on the Models page shows whether it is true.
            listed.setdefault("picture", list(listed["llm"]))
        except ProviderError as error:
            problem = str(error)
        for model_type, models in listed.items():
            known = {model.id for model in models}
            models += [
                Model(row["model"], row["model"])
                for row in self._added
                if (row["provider_id"], row["type"]) == (connection["id"], model_type)
                and row["model"] not in known
            ]
        self._lists[connection["id"]] = (listed, problem)
        return listed, problem

    def _find(self, ref: str) -> tuple[Client, str]:
        connection, model = self._split(ref)
        return open_client(connection, self._vault, self._http), model

    def _split(self, ref: str) -> tuple[Row, str]:
        connection_id, _, model = ref.partition(":")
        connection = self._connections.get(connection_id)
        if connection is None:
            raise ProviderError("The connection of this model was deleted. Choose another model.")
        return connection, model


def open_client(connection: Row, vault: Vault, http: httpx.Client) -> Client:
    provider = PROVIDERS[connection["kind"]]
    api_key = read_key(connection, vault)
    return provider.client(http, connection["name"], connection["base_url"], api_key)


def read_key(connection: Row, vault: Vault) -> str:
    """Return the saved key, or "" for a server without one."""
    if connection["api_key_encrypted"] is None:
        return ""
    try:
        return vault.decrypt(connection["api_key_encrypted"])
    except DecryptError as error:
        raise ProviderError(
            f"The saved API key of “{connection['name']}” can no longer be read, because"
            " RagItUp's secret key has changed. Enter the API key again."
        ) from error


def _groups(connection: Row, models: list[Model]) -> list[Group]:
    """Name each model with its connection, and put free ones in a group of their own."""
    name = connection["name"]
    named = [Model(f"{connection['id']}:{item.id}", item.name, item.free) for item in models]
    free = [item for item in named if item.free]
    rest = [item for item in named if not item.free]
    if not free:
        return [Group(name, rest)] if rest else []
    return [Group(f"{name}: free", free)] + ([Group(f"{name}: paid", rest)] if rest else [])
