import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import httpx

BASE_URL = "https://openrouter.ai/api/v1"
EMBED_BATCH = 64
MODALITIES = {"llm": "text", "embedding": "embeddings", "rerank": "rerank"}


class ProviderError(Exception):
    """OpenRouter could not be used. The message is shown on the page."""

    def __init__(self, message: str, temporary: bool = False) -> None:
        super().__init__(message)
        self.temporary = temporary


@dataclass(frozen=True)
class Model:
    id: str
    name: str
    free: bool


class OpenRouter:
    def __init__(self, client: httpx.Client, api_key: str) -> None:
        self._client = client
        self._api_key = api_key

    def check_key(self) -> None:
        """Raise ProviderError unless OpenRouter accepts the key."""
        self._get("/key")

    def list_models(self, model_type: str) -> list[Model]:
        data = self._get("/models", {"output_modalities": MODALITIES[model_type]})
        try:
            models = [
                Model(item["id"], item["name"], _is_free(item.get("pricing")))
                for item in data["data"]
            ]
        except (KeyError, TypeError, AttributeError) as error:
            raise ProviderError("OpenRouter sent a model list that could not be read.") from error
        return sorted(models, key=lambda model: model.name.lower())

    def require_model(self, model_type: str, model: str) -> None:
        """Raise ProviderError unless OpenRouter offers this model."""
        if model not in {item.id for item in self.list_models(model_type)}:
            raise ProviderError(f"“{model}” is not in OpenRouter's list of models.")

    def embed(self, model: str, texts: list[str], input_type: str) -> list[list[float]]:
        """Return one vector per text. input_type is "document" or "query"."""
        vectors: list[list[float]] = []
        for start in range(0, len(texts), EMBED_BATCH):
            batch = texts[start : start + EMBED_BATCH]
            body = {"model": model, "input": batch, "input_type": input_type}
            answer = self._request("POST", "/embeddings", json=body)
            try:
                found = {item["index"]: item["embedding"] for item in answer["data"]}
                vectors += [found[index] for index in range(len(batch))]
            except (KeyError, TypeError) as error:
                raise ProviderError("OpenRouter sent vectors that could not be read.") from error
        return vectors

    def rerank(self, model: str, question: str, texts: list[str]) -> list[float]:
        """Return how well each text answers the question, from 0 to 1."""
        body = {"model": model, "query": question, "documents": texts}
        answer = self._request("POST", "/rerank", json=body)
        try:
            found = {item["index"]: item["relevance_score"] for item in answer["results"]}
        except (KeyError, TypeError) as error:
            raise ProviderError("OpenRouter sent a ranking that could not be read.") from error
        return [float(found.get(index, 0)) for index in range(len(texts))]

    def chat(
        self, model: str, messages: list[dict[str, str]], options: dict[str, float]
    ) -> Iterator[str]:
        """Yield the model's answer in pieces, as they arrive."""
        body = {"model": model, "messages": messages, "stream": True, **options}
        headers = {"Authorization": f"Bearer {self._api_key}"}
        url = BASE_URL + "/chat/completions"
        try:
            with self._client.stream("POST", url, headers=headers, json=body) as response:
                _check(response)
                for line in response.iter_lines():
                    # Other lines are comments that keep the connection open.
                    if line.startswith("data:") and line != "data: [DONE]":
                        yield _piece(line.removeprefix("data:"))
        except httpx.HTTPError as error:
            raise ProviderError(
                "The connection to OpenRouter was lost. Try again.", temporary=True
            ) from error

    def _get(self, path: str, params: dict[str, str] | None = None) -> Any:
        return self._request("GET", path, params=params)

    def _request(self, method: str, path: str, **options: Any) -> Any:
        headers = {"Authorization": f"Bearer {self._api_key}"}
        try:
            response = self._client.request(method, BASE_URL + path, headers=headers, **options)
        except httpx.HTTPError as error:
            raise ProviderError(
                "OpenRouter could not be reached. Check this machine's internet connection.",
                temporary=True,
            ) from error
        _check(response)
        try:
            return response.json()
        except ValueError as error:
            raise ProviderError("OpenRouter sent an answer that could not be read.") from error


def _is_free(pricing: Any) -> bool:
    """Every price must be zero: some ranking models charge only per request."""
    if not isinstance(pricing, dict) or not pricing:
        return False
    return all(price in ("0", 0) for price in pricing.values())


def _check(response: httpx.Response) -> None:
    if response.status_code in {401, 403}:
        raise ProviderError(
            "OpenRouter did not accept this API key. Copy it again from openrouter.ai/keys."
        )
    if response.status_code == 402:
        raise ProviderError("Your OpenRouter account has no credits left. Add credits first.")
    if response.status_code == 404:
        raise ProviderError(
            "OpenRouter cannot offer this model to your account. Choose another one, or check"
            " your OpenRouter privacy settings."
        )
    if response.status_code == 429:
        raise ProviderError(
            "Too many requests to this model. Wait a minute and try again. Free models also have"
            " a limit per day.",
            temporary=True,
        )
    if not response.is_success:
        raise ProviderError(
            f"OpenRouter answered with an error (HTTP {response.status_code}). Try again later.",
            temporary=response.status_code >= 500,
        )


def _piece(data: str) -> str:
    """Return the text in one event of a streamed answer. Most events carry one or two words."""
    try:
        event = json.loads(data)
        if "error" in event:
            # The status was already sent as 200, so a later failure arrives as an event.
            raise ProviderError(
                "The model stopped before the answer was finished. Try again.", temporary=True
            )
        return "".join(choice["delta"].get("content") or "" for choice in event["choices"])
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise ProviderError("OpenRouter sent an answer that could not be read.") from error
