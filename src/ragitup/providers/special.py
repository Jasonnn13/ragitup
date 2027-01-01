"""Providers that differ from the OpenAI API format, each in one class."""

import re
from collections.abc import Iterator
from typing import Any, ClassVar

from ragitup.providers.client import (
    Client,
    KeyRejected,
    Messages,
    Model,
    ProviderError,
    Tokens,
)

_NOT_FOR_CHAT = re.compile(
    "live|omni|banana|lyria|genie|robotics|antigravity|deep-research|computer-use|decision|^aqa$"
)
_MODALITIES = {"llm": "text", "embedding": "embeddings", "rerank": "rerank"}


class OpenRouter(Client):
    asks_tokens: ClassVar[dict[str, Any]] = {}

    def check(self) -> None:
        # The list of models can be read without a key.
        self._get("/key")

    def list_models(self) -> dict[str, list[Model]]:
        found = {model_type: self._list(modality) for model_type, modality in _MODALITIES.items()}
        return found | {"picture": [model for model in found["llm"] if model.sees]}

    def _list(self, modality: str) -> list[Model]:
        answer = self._get("/models", {"output_modalities": modality})
        try:
            models = [
                Model(
                    item["id"],
                    item["name"],
                    _is_free(item.get("pricing")),
                    "image" in item.get("architecture", {}).get("input_modalities", []),
                )
                for item in answer["data"]
            ]
        except (KeyError, TypeError, AttributeError) as error:
            raise self._unreadable("a model list") from error
        return sorted(models, key=lambda model: model.name.lower())

    def _embed_options(self, input_type: str) -> dict[str, str]:
        return {"input_type": input_type}


class Anthropic(Client):
    """Uses the Messages API. Anthropic has no embedding or ranking models."""

    def list_models(self) -> dict[str, list[Model]]:
        answer = self._get("/models", {"limit": "1000"})
        try:
            models = [Model(item["id"], item["display_name"]) for item in answer["data"]]
        except (KeyError, TypeError) as error:
            raise self._unreadable("a model list") from error
        return {"llm": models, "embedding": [], "rerank": []}

    def chat(
        self,
        model: str,
        messages: Messages,
        options: dict[str, float],
        tokens: Tokens | None = None,
    ) -> Iterator[str]:
        # This version of the API has no temperature or similar options, so they are left out.
        body = {
            "model": model,
            "max_tokens": 16_000,
            "system": "\n\n".join(m["content"] for m in messages if m["role"] == "system"),
            "messages": [m for m in messages if m["role"] != "system"],
            "stream": True,
        }
        yield from self._stream("/messages", body, tokens)

    def _picture(self, data: str) -> dict[str, Any]:
        source = {"type": "base64", "media_type": "image/jpeg", "data": data}
        return {"type": "image", "source": source}

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self._api_key, "anthropic-version": "2026-10-21"}

    def _piece(self, event: Any) -> str:
        if event["type"] == "error":
            raise self._stopped()
        if event["type"] == "message_delta" and event["delta"].get("stop_reason") == "refusal":
            raise ProviderError("The model refused to answer this question.")
        if event["type"] == "content_block_delta" and event["delta"]["type"] == "text_delta":
            return str(event["delta"]["text"])
        return ""

    def _usage(self, event: Any) -> dict[str, Any]:
        # The first event has it inside the message, and the last one next to it.
        usage = event.get("message", event).get("usage") or {}
        return {"read": usage.get("input_tokens"), "written": usage.get("output_tokens")}


class Gemini(Client):
    def list_models(self) -> dict[str, list[Model]]:
        found = super().list_models()
        # Its list also names models for video, music, robots and spoken conversations.
        found["llm"] = [model for model in found["llm"] if not _NOT_FOR_CHAT.search(model.id)]
        return found

    def _model_id(self, model: str) -> str:
        return model.removeprefix("models/")


class Mistral(Client):
    # Its limit is in tokens per request and is not documented, so requests stay small.
    batch = 16
    asks_tokens: ClassVar[dict[str, Any]] = {}


class Local(Client):
    """A model server on the user's own machine, which may first have to load the model."""

    batch = 16
    patience = 300


class Other(Client):
    """A provider whose limits we do not know. Qwen takes the fewest texts at once, which is 10."""

    batch = 10


class OpenList(Other):
    """A provider that lists its models without a key, so the list does not prove the key."""

    def check(self) -> None:
        models = self.list_models()["llm"]
        question = [{"role": "user", "content": "OK"}]
        body = {"model": models[0].id if models else "", "messages": question, "max_tokens": 1}
        try:
            self._post("/chat/completions", body)
        except KeyRejected:
            raise
        except ProviderError:
            # Any other problem is about this one model, which nobody has chosen yet.
            return


class Nvidia(OpenList):
    def _embed_options(self, input_type: str) -> dict[str, str]:
        return {"input_type": "query" if input_type == "query" else "passage"}


class Perplexity(OpenList):
    """Its list names models of other companies, which this interface does not offer."""

    def list_models(self) -> dict[str, list[Model]]:
        names = ["sonar", "sonar-pro", "sonar-reasoning-pro", "sonar-deep-research"]
        return {"llm": [Model(name, name) for name in names], "embedding": [], "rerank": []}


class EmpirioLabs(Other):
    def _url(self, path: str) -> str:
        return self._base_url + ("/reranks" if path == "/rerank" else path)


class Qwen(Other):
    def _url(self, path: str) -> str:
        own = {"/rerank": "/compatible-api/v1/reranks"}
        return self._base_url + own.get(path, "/compatible-mode/v1" + path)


class HuaweiCloud(Other):
    def _url(self, path: str) -> str:
        return self._base_url + ("/v1" if path in {"/embeddings", "/rerank"} else "/v2") + path


class Cohere(Client):
    """Its own API lists and ranks, and a second one in the OpenAI format does the rest."""

    def list_models(self) -> dict[str, list[Model]]:
        answer = self._get("/models", {"page_size": "1000"})
        types = {"chat": "llm", "embed": "embedding", "rerank": "rerank"}
        found: dict[str, list[Model]] = {model_type: [] for model_type in types.values()}
        try:
            for item in sorted(answer["models"], key=lambda item: item["name"]):
                for endpoint, model_type in types.items():
                    if endpoint in item["endpoints"] and not item.get("is_deprecated"):
                        found[model_type].append(Model(item["name"], item["name"]))
        except (KeyError, TypeError, AttributeError) as error:
            raise self._unreadable("a model list") from error
        return found

    def chat(
        self,
        model: str,
        messages: Messages,
        options: dict[str, float],
        tokens: Tokens | None = None,
    ) -> Iterator[str]:
        # Cohere's name for the system role in this format.
        roles = {"system": "developer"}
        renamed = [m | {"role": roles.get(m["role"], m["role"])} for m in messages]
        yield from super().chat(model, renamed, options, tokens)

    def _url(self, path: str) -> str:
        own = {"/models": "/v1/models", "/rerank": "/v2/rerank"}
        return self._base_url + own.get(path, "/compatibility/v1" + path)


class _Unlisted(Client):
    """A provider that cannot be asked for its models."""

    batch = 32
    models: dict[str, list[str]]

    def check(self) -> None:
        self.embed(self.models["embedding"][0], ["OK"], "query")

    def list_models(self) -> dict[str, list[Model]]:
        return {"llm": []} | {
            model_type: [Model(name, name) for name in names]
            for model_type, names in self.models.items()
        }


class Voyage(_Unlisted):
    models = {  # noqa: RUF012
        "embedding": ["voyage-4", "voyage-4-large", "voyage-4-lite"],
        "rerank": ["rerank-3", "rerank-3-lite"],
    }

    def _embed_options(self, input_type: str) -> dict[str, str]:
        return {"input_type": input_type}


class Jina(_Unlisted):
    models = {  # noqa: RUF012
        "embedding": ["jina-embeddings-v5-text-small", "jina-embeddings-v5-text-nano"],
        "rerank": ["jina-reranker-v3.5", "jina-reranker-v3"],
    }

    def _embed_options(self, input_type: str) -> dict[str, str]:
        return {"task": "retrieval.query" if input_type == "query" else "retrieval.passage"}


def _is_free(pricing: Any) -> bool:
    """Every price must be zero: some ranking models charge only per request."""
    if not isinstance(pricing, dict) or not pricing:
        return False
    return all(price in ("0", 0) for price in pricing.values())
