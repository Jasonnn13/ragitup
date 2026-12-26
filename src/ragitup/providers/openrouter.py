from dataclasses import dataclass
from typing import Any

import httpx

BASE_URL = "https://openrouter.ai/api/v1"
MODALITIES = {"llm": "text", "embedding": "embeddings", "rerank": "rerank"}


class ProviderError(Exception):
    """OpenRouter could not be used. The message is shown on the page."""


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

    def _get(self, path: str, params: dict[str, str] | None = None) -> Any:
        headers = {"Authorization": f"Bearer {self._api_key}"}
        try:
            response = self._client.get(BASE_URL + path, params=params, headers=headers)
        except httpx.HTTPError as error:
            raise ProviderError(
                "OpenRouter could not be reached. Check this machine's internet connection."
            ) from error
        if response.status_code in {401, 403}:
            raise ProviderError(
                "OpenRouter did not accept this API key. Copy it again from openrouter.ai/keys."
            )
        if not response.is_success:
            raise ProviderError(
                f"OpenRouter answered with an error (HTTP {response.status_code}). Try again later."
            )
        try:
            return response.json()
        except ValueError as error:
            raise ProviderError("OpenRouter sent an answer that could not be read.") from error
