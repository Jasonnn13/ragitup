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
            models = [Model(item["id"], item["name"]) for item in data["data"]]
        except (KeyError, TypeError) as error:
            raise ProviderError("OpenRouter sent a model list that could not be read.") from error
        return sorted(models, key=lambda model: model.name.lower())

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
        if response.status_code in {401, 403}:
            raise ProviderError(
                "OpenRouter did not accept this API key. Copy it again from openrouter.ai/keys."
            )
        if response.status_code == 402:
            raise ProviderError("Your OpenRouter account has no credits left. Add credits first.")
        if not response.is_success:
            raise ProviderError(
                f"OpenRouter answered with an error (HTTP {response.status_code})."
                " Try again later.",
                temporary=response.status_code == 429 or response.status_code >= 500,
            )
        try:
            return response.json()
        except ValueError as error:
            raise ProviderError("OpenRouter sent an answer that could not be read.") from error
