"""Talks to one model provider in the OpenAI API format, which most providers follow."""

import json
import math
import re
from base64 import b64encode
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, ClassVar

import httpx

from ragitup.characters import without_halves

MODEL_TYPES = ("llm", "embedding", "rerank", "picture")
# Seconds to wait for a connection, and for a list of models.
CONNECT_TIMEOUT = 10
MAX_REASON = 300

# Providers rarely say what a model is for, but its name nearly always does.
_WORDS = r"(?:^|[-_./: ])(?:{})(?:$|[-_./: ])"
_RANKING = re.compile("rerank", re.IGNORECASE)
_EMBEDDING = re.compile("embed|" + _WORDS.format("bge|gte|e5|minilm"), re.IGNORECASE)
_NOT_FOR_TEXT = re.compile(
    _WORDS.format(
        "tts|whisper|dall-e|image|imagen|audio|realtime|transcribe|moderation|sora|veo|speech|ocr"
    ),
    re.IGNORECASE,
)


class ProviderError(Exception):
    """A model provider could not be used. The text is shown on the page.

    reason is the provider's own explanation. It could repeat what was sent, so logs use `message`.
    """

    def __init__(self, message: str, temporary: bool = False, reason: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.temporary = temporary
        self.reason = reason

    def __str__(self) -> str:
        return f"{self.message} The provider says: “{self.reason}”" if self.reason else self.message


class _NotAccepted(ProviderError):
    """The provider did not accept something in the request."""


class KeyRejected(ProviderError):
    """The provider did not accept the API key."""


@dataclass(frozen=True)
class Model:
    id: str
    name: str
    free: bool = False
    # Whether the provider says that it understands pictures.
    sees: bool = False


@dataclass
class Tokens:
    """How much a model read and wrote for one answer. None: the provider did not say it."""

    read: int | None = None
    written: int | None = None


# The content is text, except where a picture is sent.
Messages = list[dict[str, Any]]


class Client:
    """A provider in the OpenAI API format. Subclasses override what a provider does differently."""

    # Texts per embedding request.
    batch = 64
    # Seconds to wait for the next part of an answer.
    patience = 60
    # What makes the provider say how many tokens an answer used. Empty: it always does.
    asks_tokens: ClassVar[dict[str, Any]] = {"stream_options": {"include_usage": True}}

    def __init__(self, http: httpx.Client, name: str, base_url: str, api_key: str) -> None:
        self._http = http
        self._name = name
        self._base_url = base_url
        self._api_key = api_key

    def check(self) -> None:
        """Raise ProviderError unless the provider answers and accepts the key."""
        self.list_models()

    def list_models(self) -> dict[str, list[Model]]:
        """Return the models of each type.

        Without the type "picture", every answer model could be one.
        """
        answer = self._get("/models")
        try:
            # Together AI sends the list without anything around it.
            items = answer if isinstance(answer, list) else answer["data"]
            ids = sorted({self._model_id(item["id"]) for item in items})
        except (KeyError, TypeError, AttributeError) as error:
            raise self._unreadable("a model list") from error
        found: dict[str, list[Model]] = {"llm": [], "embedding": [], "rerank": []}
        for model in ids:
            if model_type := _type_of(model):
                found[model_type].append(Model(model, model))
        return found

    def embed(self, model: str, texts: list[str], input_type: str) -> list[list[float]]:
        """Return one vector per text. input_type is "document" or "query"."""
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch):
            vectors += self._embed_batch(model, texts[start : start + self.batch], input_type)
        return vectors

    def rerank(self, model: str, question: str, texts: list[str]) -> list[float]:
        """Return how well each text answers the question, from 0 to 1."""
        body = {"model": model, "query": question, "documents": texts}
        answer = self._post("/rerank", body)
        try:
            # Voyage calls the list "data", all others "results".
            items = answer["results"] if "results" in answer else answer["data"]
            found = {item["index"]: float(item["relevance_score"]) for item in items}
            if not all(map(math.isfinite, found.values())):
                raise ValueError("a score is not a number")
        except (KeyError, TypeError, ValueError) as error:
            raise self._unreadable("a ranking") from error
        return [found.get(index, 0.0) for index in range(len(texts))]

    def chat(
        self,
        model: str,
        messages: Messages,
        options: dict[str, float],
        tokens: Tokens | None = None,
    ) -> Iterator[str]:
        """Yield the model's answer in pieces, as they arrive. Count its tokens, if asked to."""
        body = {"model": model, "messages": messages, "stream": True}
        asks = self.asks_tokens if tokens else {}
        # Many reasoning models refuse a temperature or a penalty instead of ignoring it, and some
        # servers refuse to be asked for the tokens.
        extras: list[dict[str, Any]] = []
        for extra in (options | asks, options, asks, {}):
            if extra not in extras:
                extras.append(extra)
        for extra in extras:
            try:
                yield from self._stream("/chat/completions", body | extra, tokens)
                return
            except _NotAccepted:
                if extra == extras[-1]:
                    raise

    def look(self, model: str, instructions: str, text: str, picture: bytes) -> Iterator[str]:
        """Yield what a model writes about a JPEG picture, in pieces."""
        parts = [self._picture(b64encode(picture).decode()), {"type": "text", "text": text}]
        messages: Messages = [
            {"role": "system", "content": instructions},
            {"role": "user", "content": parts},
        ]
        return self.chat(model, messages, {})

    def _picture(self, data: str) -> dict[str, Any]:
        """Return a picture as a part of a message."""
        return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}}

    def _model_id(self, model: str) -> str:
        return model

    def _embed_options(self, input_type: str) -> dict[str, str]:
        """Return how this provider is told whether it gets documents or a question."""
        return {}

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}

    def _url(self, path: str) -> str:
        return self._base_url + path

    def _piece(self, event: Any) -> str:
        """Return the text in one event of a streamed answer. Most carry one or two words."""
        if event.get("error"):
            # The status was already sent as 200, so a later failure arrives as an event.
            raise self._stopped()
        return "".join(choice["delta"].get("content") or "" for choice in event["choices"])

    def _usage(self, event: Any) -> dict[str, Any]:
        """Return what one event of a streamed answer says about the tokens used so far."""
        usage = event.get("usage") or {}
        return {"read": usage.get("prompt_tokens"), "written": usage.get("completion_tokens")}

    def _embed_batch(self, model: str, texts: list[str], input_type: str) -> list[list[float]]:
        body = {"model": model, "input": texts, **self._embed_options(input_type)}
        answer = self._post("/embeddings", body)
        try:
            found = {
                item.get("index", number): item["embedding"]
                for number, item in enumerate(answer["data"])
            }
            if len(found) == 1 and len(texts) > 1:
                # Some models that also read pictures join all texts into one vector.
                return [self._embed_batch(model, [text], input_type)[0] for text in texts]
            vectors = [found[index] for index in range(len(texts))]
            # The sum shows whether there are only numbers. Some servers send null or NaN.
            if not all(vector and math.isfinite(sum(vector)) for vector in vectors):
                raise ValueError("a vector is empty or not made of numbers")
            return vectors
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise self._unreadable("vectors") from error

    def _stream(
        self, path: str, body: dict[str, Any], tokens: Tokens | None = None
    ) -> Iterator[str]:
        options: dict[str, Any] = {"headers": self._headers(), "json": body}
        # The first half of a character, whose second half may be in the next piece.
        half = ""
        try:
            with self._http.stream(
                "POST", self._url(path), timeout=self._timeout(), **options
            ) as response:
                if not response.is_success:
                    response.read()
                self._check_status(response)
                for line in response.iter_lines():
                    # Other lines name the event or keep the connection open.
                    if not line.startswith("data:"):
                        continue
                    data = line.removeprefix("data:").strip()
                    if data == "[DONE]":
                        continue
                    try:
                        event = json.loads(data)
                        text = half + self._piece(event)
                        half = text[-1:] if "\ud800" <= text[-1:] <= "\udbff" else ""
                        yield without_halves(text.removesuffix(half))
                        for name, count in self._usage(event).items() if tokens else ():
                            if isinstance(count, int):
                                setattr(tokens, name, count)
                    except (ValueError, KeyError, TypeError, AttributeError) as error:
                        raise self._unreadable("an answer") from error
                if half:
                    yield without_halves(half)
        except httpx.ReadTimeout as error:
            raise self._too_slow() from error
        except httpx.HTTPError as error:
            raise ProviderError(
                f"The connection to {self._name} was lost. Try again.", temporary=True
            ) from error

    def _get(self, path: str, params: dict[str, str] | None = None) -> Any:
        return self._request("GET", path, params=params, timeout=CONNECT_TIMEOUT)

    def _post(self, path: str, body: dict[str, Any]) -> Any:
        return self._request("POST", path, json=body, timeout=self._timeout())

    def _timeout(self) -> httpx.Timeout:
        return httpx.Timeout(self.patience, connect=CONNECT_TIMEOUT)

    def _request(self, method: str, path: str, **options: Any) -> Any:
        try:
            response = self._http.request(
                method, self._url(path), headers=self._headers(), **options
            )
        except httpx.ReadTimeout as error:
            raise self._too_slow() from error
        except httpx.HTTPError as error:
            raise ProviderError(
                f"{self._name} could not be reached. Check its address and this machine's"
                " internet connection.",
                temporary=True,
            ) from error
        self._check_status(response)
        try:
            return response.json()
        except ValueError as error:
            raise self._unreadable("an answer") from error

    def _check_status(self, response: httpx.Response) -> None:
        if response.is_success:
            return
        status = response.status_code
        reason = _reason(response, self._api_key)
        # Only lists are read with GET. Gemini answers 400 there when the key is wrong.
        is_list = response.request.method == "GET"
        if status in {401, 403} or (status == 400 and is_list):
            raise KeyRejected(
                f"{self._name} did not accept this API key. Copy it again from the provider."
            )
        if status == 402:
            raise ProviderError(
                f"Your {self._name} account has no credits left. Add some first.", reason=reason
            )
        if status == 404 and is_list:
            raise ProviderError(
                f"{self._name} was not found at this address. Check the address.", reason=reason
            )
        if status == 404:
            raise ProviderError(
                f"{self._name} cannot offer this model to your account. Choose another one, or"
                " check your privacy settings there.",
                reason=reason,
            )
        if status == 429:
            raise ProviderError(
                f"Too many requests to {self._name}. Wait a minute and try again. Free models"
                " also have a limit per day.",
                temporary=True,
                reason=reason,
            )
        if status in {400, 422}:
            raise _NotAccepted(
                f"{self._name} did not accept the request (HTTP {status}). Try another model.",
                reason=reason,
            )
        raise ProviderError(
            f"{self._name} answered with an error (HTTP {status}). Try again later.",
            temporary=status >= 500,
            reason=reason,
        )

    def _too_slow(self) -> ProviderError:
        return ProviderError(
            f"{self._name} did not answer in time. The model may be overloaded. Try again later or"
            " choose another model.",
            temporary=True,
        )

    def _unreadable(self, what: str) -> ProviderError:
        return ProviderError(f"{self._name} sent {what} that could not be read.")

    def _stopped(self) -> ProviderError:
        return ProviderError(
            "The model stopped before the answer was finished. Try again.", temporary=True
        )


def _reason(response: httpx.Response, api_key: str) -> str:
    """Return the provider's own explanation, shortened and without the key."""
    try:
        found = response.json()
    except ValueError:
        return ""
    if isinstance(found, list) and found:
        found = found[0]
    # Providers write {"error": {"message": ...}}, {"error": ...}, {"message": ...} or a "detail".
    for name in ("error", "message", "detail"):
        if isinstance(found, dict):
            found = found.get(name, found)
    if not isinstance(found, str):
        return ""
    text = " ".join(without_halves(found).split())
    if api_key:
        text = text.replace(api_key, "...")
    return text if len(text) <= MAX_REASON else f"{text[:MAX_REASON]}..."


def _type_of(model: str) -> str | None:
    if _RANKING.search(model):
        return "rerank"
    if _EMBEDDING.search(model):
        return "embedding"
    return None if _NOT_FOR_TEXT.search(model) else "llm"
