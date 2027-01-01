"""What each provider is sent, and how its answers are read."""

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from ragitup.providers.catalog import PROVIDERS
from ragitup.providers.client import Client, Model, ProviderError, Tokens

QUESTION = [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Hi"}]
Reply = Callable[[httpx.Request], httpx.Response]


def client(kind: str, reply: Reply) -> Client:
    provider = PROVIDERS[kind]
    http = httpx.Client(transport=httpx.MockTransport(reply))
    return provider.client(http, provider.label, provider.base_url or "http://models.test/v1", "k")


def body(request: httpx.Request) -> Any:
    return json.loads(request.content)


def events(*items: dict[str, Any]) -> httpx.Response:
    lines = [f"event: {item.get('type')}\ndata: {json.dumps(item)}\n\n" for item in items]
    return httpx.Response(200, text="".join(lines))


def said(text: str) -> dict[str, Any]:
    return {"choices": [{"delta": {"content": text}}]}


def test_anthropic_answers() -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        assert request.url == "https://api.anthropic.com/v1/messages"
        assert request.headers["x-api-key"] == "k"
        assert "authorization" not in request.headers
        sent = body(request)
        # This version of the API refuses a temperature.
        assert set(sent) == {"model", "max_tokens", "system", "messages", "stream"}
        assert (sent["system"], sent["messages"]) == ("Be brief.", QUESTION[1:])
        return events(
            {"type": "message_start", "message": {}},
            {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "?"}},
            {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hel"}},
            {"type": "ping"},
            {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "lo"}},
            {"type": "message_stop"},
        )

    assert "".join(client("anthropic", reply).chat("m", QUESTION, {"temperature": 0.1})) == "Hello"


def test_anthropic_problems_during_an_answer() -> None:
    failed = client("anthropic", lambda r: events({"type": "error", "error": {}}))
    with pytest.raises(ProviderError, match="stopped before"):
        list(failed.chat("m", QUESTION, {}))
    refusal = {"type": "message_delta", "delta": {"stop_reason": "refusal"}}
    with pytest.raises(ProviderError, match="refused"):
        list(client("anthropic", lambda r: events(refusal)).chat("m", QUESTION, {}))


def test_anthropic_counts_tokens() -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        return events(
            {"type": "message_start", "message": {"usage": {"input_tokens": 90}}},
            {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hi"}},
            {"type": "message_delta", "delta": {}, "usage": {"output_tokens": 7}},
        )

    tokens = Tokens()
    assert list(client("anthropic", reply).chat("m", QUESTION, {}, tokens)) == ["", "Hi", ""]
    assert tokens == Tokens(90, 7)


@pytest.mark.parametrize("kind", ["openai", "openrouter", "mistral", "cohere"])
@pytest.mark.parametrize("refused", [set(), {"temperature"}, {"stream_options"}, {"top_p"}])
def test_tokens_are_counted_without_losing_a_setting(kind: str, refused: set[str]) -> None:
    accepted = []

    def reply(request: httpx.Request) -> httpx.Response:
        sent = body(request)
        if refused & set(sent):
            return httpx.Response(400)
        accepted.append(sent)
        used = {"choices": [], "usage": {"prompt_tokens": 90, "completion_tokens": 7}}
        return events(said("Hi") | {"usage": None}, used)

    tokens = Tokens()
    assert "".join(client(kind, reply).chat("m", QUESTION, {"temperature": 0.1}, tokens)) == "Hi"
    assert tokens == Tokens(90, 7)
    [sent] = accepted
    assert ("temperature" in sent) == (refused != {"temperature"})
    asked = kind in {"openai", "cohere"} and refused != {"stream_options"}
    assert ("stream_options" in sent) == asked


@pytest.mark.parametrize("usage", [None, {}, {"prompt_tokens": "many"}])
def test_answer_without_a_token_count_is_still_an_answer(usage: Any) -> None:
    tokens = Tokens()
    model = client("compatible", lambda r: events(said("Hi") | {"usage": usage}))
    assert list(model.chat("m", QUESTION, {}, tokens)) == ["Hi"]
    assert tokens == Tokens()


def test_anthropic_models() -> None:
    models = {"data": [{"id": "claude-x", "display_name": "Claude X"}]}
    listed = client("anthropic", lambda r: httpx.Response(200, json=models)).list_models()
    assert listed == {"llm": [Model("claude-x", "Claude X")], "embedding": [], "rerank": []}


def test_model_that_refuses_a_setting_is_asked_again_without_it() -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400) if "temperature" in body(request) else events(said("Hi"))

    assert list(client("openai", reply).chat("m", QUESTION, {"temperature": 0.1})) == ["Hi"]
    with pytest.raises(ProviderError, match="HTTP 400"):
        list(client("openai", lambda r: httpx.Response(400)).chat("m", QUESTION, {}))


def test_types_are_read_from_the_names() -> None:
    names = ["gpt-6", "text-embedding-3-small", "gpt-image-2", "tts-1", "bge-reranker-v2-m3"]
    names += ["bge-m3", "sorata-7b", "gpt-realtime"]
    answer = {"data": [{"id": name} for name in names]}
    listed = client("compatible", lambda r: httpx.Response(200, json=answer)).list_models()
    assert {kind: [model.id for model in models] for kind, models in listed.items()} == {
        "llm": ["gpt-6", "sorata-7b"],
        "embedding": ["bge-m3", "text-embedding-3-small"],
        "rerank": ["bge-reranker-v2-m3"],
    }


def test_gemini_names_and_wrong_key() -> None:
    answer = {"data": [{"id": "models/gemini-4-flash"}]}
    listed = client("gemini", lambda r: httpx.Response(200, json=answer)).list_models()
    assert listed["llm"] == [Model("gemini-4-flash", "gemini-4-flash")]
    with pytest.raises(ProviderError, match="did not accept this API key"):
        client("gemini", lambda r: httpx.Response(400)).check()


def test_one_vector_for_several_texts_is_not_accepted() -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        texts = body(request)["input"]
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [len(texts[0])]}]})

    assert client("gemini", reply).embed("m", ["a", "bbb"], "document") == [[1], [3]]


def test_texts_are_sent_in_batches_and_stay_in_order() -> None:
    sizes = []

    def reply(request: httpx.Request) -> httpx.Response:
        texts = body(request)["input"]
        sizes.append(len(texts))
        items = [{"index": n, "embedding": [float(text)]} for n, text in enumerate(texts)]
        return httpx.Response(200, json={"data": items[::-1]})

    vectors = client("mistral", reply).embed("m", [str(n) for n in range(20)], "document")
    assert vectors == [[float(n)] for n in range(20)]
    assert sizes == [16, 4]


@pytest.mark.parametrize(
    ("kind", "document", "query"),
    [
        ("voyage", {"input_type": "document"}, {"input_type": "query"}),
        ("jina", {"task": "retrieval.passage"}, {"task": "retrieval.query"}),
        ("openrouter", {"input_type": "document"}, {"input_type": "query"}),
        ("openai", {}, {}),
    ],
)
def test_embedding_models_are_told_what_they_get(
    kind: str, document: dict[str, str], query: dict[str, str]
) -> None:
    sent = []

    def reply(request: httpx.Request) -> httpx.Response:
        sent.append(body(request))
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0]}]})

    for input_type in ("document", "query"):
        client(kind, reply).embed("m", ["a"], input_type)
    assert sent == [{"model": "m", "input": ["a"]} | extra for extra in (document, query)]


def test_cohere_uses_two_interfaces() -> None:
    paths = []

    def reply(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path == "/v1/models":
            models = [
                {"name": "command-x", "endpoints": ["chat", "generate"]},
                {"name": "embed-x", "endpoints": ["embed"]},
                {"name": "old", "endpoints": ["chat"], "is_deprecated": True},
                {"name": "rerank-x", "endpoints": ["rerank"]},
            ]
            return httpx.Response(200, json={"models": models})
        if request.url.path == "/v2/rerank":
            return httpx.Response(200, json={"results": [{"index": 1, "relevance_score": 0.9}]})
        assert body(request)["messages"][0]["role"] == "developer"
        return events(said("Hi"))

    cohere = client("cohere", reply)
    names = {kind: [m.id for m in models] for kind, models in cohere.list_models().items()}
    assert names == {"llm": ["command-x"], "embedding": ["embed-x"], "rerank": ["rerank-x"]}
    assert cohere.rerank("rerank-x", "q", ["a", "b"]) == [0.0, 0.9]
    assert list(cohere.chat("command-x", QUESTION, {})) == ["Hi"]
    assert paths == ["/v1/models", "/v2/rerank", "/compatibility/v1/chat/completions"]


def test_voyage_ranking() -> None:
    scores = {"data": [{"index": 1, "relevance_score": 0.8}, {"index": 0, "relevance_score": 0.1}]}
    voyage = client("voyage", lambda r: httpx.Response(200, json=scores))
    assert voyage.rerank("rerank-3", "q", ["a", "b"]) == [0.1, 0.8]


@pytest.mark.parametrize("vector", [None, [], [None, 0.5], ["0.5"], "abc", [float("nan"), 0.5]])
def test_unusable_vector_is_explained(vector: Any) -> None:
    # Some model servers send null or NaN when a model fails.
    answer = json.dumps({"data": [{"index": 0, "embedding": vector}]})
    broken = client("compatible", lambda r: httpx.Response(200, text=answer))
    with pytest.raises(ProviderError, match="vectors that could not be read"):
        broken.embed("m", ["a"], "query")


def test_ranking_without_a_number_is_explained() -> None:
    answer = json.dumps({"results": [{"index": 0, "relevance_score": float("nan")}]})
    broken = client("compatible", lambda r: httpx.Response(200, text=answer))
    with pytest.raises(ProviderError, match="ranking that could not be read"):
        broken.rerank("m", "q", ["a"])


def test_redirect_does_not_receive_the_key() -> None:
    hosts = []

    def reply(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://elsewhere.test/"})

    with pytest.raises(ProviderError, match="HTTP 302"):
        client("compatible", reply).check()
    assert hosts == ["models.test"]


@pytest.mark.parametrize(
    ("answer", "shown"),
    [
        ({"error": {"message": "DEGRADED function"}}, "The provider says: “DEGRADED function”"),
        ([{"error": {"code": 400, "message": "Quota  used\nup"}}], "“Quota used up”"),
        ({"error": "model not loaded"}, "“model not loaded”"),
        ({"message": "too long"}, "“too long”"),
        ({"detail": "no such model"}, "“no such model”"),
        ({"message": "x" * 400}, "“" + "x" * 300 + "...”"),
        ({"message": "your key k-secret is bad"}, "“your key ... is bad”"),
        ({"detail": [{"loc": ["body"]}]}, "Try another model."),
        ("text", "“text”"),
    ],
)
def test_explanation_of_the_provider_is_shown(answer: Any, shown: str) -> None:
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(400, json=answer)))
    failing = Client(http, "Acme", "http://models.test/v1", "k-secret")
    for call in (
        lambda: failing.embed("m", ["a"], "query"),
        lambda: list(failing.chat("m", QUESTION, {})),
    ):
        with pytest.raises(ProviderError) as caught:
            call()
        assert str(caught.value).endswith(shown)
        assert "The provider says" not in caught.value.args[0]


def test_model_that_does_not_answer_is_not_called_unreachable() -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    slow = client("openrouter", reply)
    for call in (lambda: slow.embed("m", ["a"], "query"), lambda: list(slow.chat("m", [], {}))):
        with pytest.raises(ProviderError, match="did not answer in time") as caught:
            call()
        assert caught.value.temporary


def test_gemini_lists_only_models_for_text() -> None:
    names = ["gemini-flash-latest", "gemini-omni-1.2-flash", "gemini-4-live", "lyria-4", "aqa"]
    names += ["nano-banana-pro-preview", "gemini-embedding-2", "gemma-4-31b-it"]
    answer = {"data": [{"id": f"models/{name}"} for name in names]}
    listed = client("gemini", lambda r: httpx.Response(200, json=answer)).list_models()
    assert [model.id for model in listed["llm"]] == ["gemini-flash-latest", "gemma-4-31b-it"]
    assert [model.id for model in listed["embedding"]] == ["gemini-embedding-2"]


def test_gemini_leaves_out_the_first_number() -> None:
    items = [{"embedding": [1.0]}, {"embedding": [2.0], "index": 1}]
    gemini = client("gemini", lambda r: httpx.Response(200, json={"data": items}))
    assert gemini.embed("m", ["a", "b"], "document") == [[1.0], [2.0]]


@pytest.mark.parametrize(
    ("kind", "part"),
    [
        ("openai", {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,SEk="}}),
        (
            "anthropic",
            {
                "type": "image",
                "source": {"type": "base64", "media_type": "image/jpeg", "data": "SEk="},
            },
        ),
    ],
)
def test_pictures_are_sent_in_the_format_of_the_provider(kind: str, part: dict[str, Any]) -> None:
    sent = []

    def reply(request: httpx.Request) -> httpx.Response:
        sent.append(body(request)["messages"][-1])
        return events()

    list(client(kind, reply).look("m", "Describe it.", "Page 1", b"HI"))
    assert sent == [{"role": "user", "content": [part, {"type": "text", "text": "Page 1"}]}]


def test_a_list_without_anything_around_it_is_read() -> None:
    answer = [{"id": "acme/chat"}, {"id": "acme/embed"}]
    listed = client("together", lambda r: httpx.Response(200, json=answer)).list_models()
    assert [model.id for model in listed["llm"]] == ["acme/chat"]
    assert [model.id for model in listed["embedding"]] == ["acme/embed"]


@pytest.mark.parametrize("kind", ["novita", "nvidia", "perplexity"])
def test_wrong_key_is_found_although_the_list_is_public(kind: str) -> None:
    statuses = [401, 200, 400, 410, 429, 503]

    def reply(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "acme/chat"}]})
        assert body(request)["max_tokens"] == 1
        return httpx.Response(statuses.pop(0), json={})

    with pytest.raises(ProviderError, match="did not accept this API key"):
        client(kind, reply).check()
    # The model may be gone or busy, which says nothing about the key.
    while statuses:
        client(kind, reply).check()


@pytest.mark.parametrize(
    ("kind", "models", "chat", "embeddings", "rerank"),
    [
        (
            "qwen",
            "/compatible-mode/v1/models",
            "/compatible-mode/v1/chat/completions",
            "/compatible-mode/v1/embeddings",
            "/compatible-api/v1/reranks",
        ),
        ("huaweicloud", "/v2/models", "/v2/chat/completions", "/v1/embeddings", "/v1/rerank"),
        ("empiriolabs", "/v1/models", "/v1/chat/completions", "/v1/embeddings", "/v1/reranks"),
        (
            "zhipu",
            "/api/paas/v4/models",
            "/api/paas/v4/chat/completions",
            "/api/paas/v4/embeddings",
            "/api/paas/v4/rerank",
        ),
    ],
)
def test_addresses_of_providers_with_their_own_paths(
    kind: str, models: str, chat: str, embeddings: str, rerank: str
) -> None:
    paths = []

    def reply(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path == chat:
            return events(said("Hi"))
        items = [{"index": 0, "embedding": [1.0], "relevance_score": 0.5, "id": "m"}]
        return httpx.Response(200, json={"data": items})

    provider = client(kind, reply)
    provider.list_models()
    list(provider.chat("m", QUESTION, {}))
    provider.embed("m", ["a"], "query")
    provider.rerank("m", "q", ["a"])
    assert paths == [models, chat, embeddings, rerank]


def test_catalog_is_complete_and_uses_https_outside() -> None:
    labels = [provider.label.lower() for provider in PROVIDERS.values()]
    assert len(set(labels)) == len(labels)
    for kind, provider in PROVIDERS.items():
        local = provider.base_url.startswith("http://host.docker.internal")
        assert provider.base_url.startswith("https://") or local or kind == "compatible"
        assert provider.needs_key is not (local or kind == "compatible")
        assert provider.key_url.startswith("https://") or not provider.key_url
