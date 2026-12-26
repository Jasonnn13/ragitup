"""The model providers a connection can use."""

from dataclasses import dataclass

from ragitup.providers.client import Client
from ragitup.providers.special import (
    Anthropic,
    Cohere,
    Gemini,
    Jina,
    Local,
    Mistral,
    OpenRouter,
    Voyage,
)

_LOCAL = (
    " If RagItUp runs in Docker and the server on the same machine, keep host.docker.internal in"
    " the address, and let the server accept connections from outside itself."
)


@dataclass(frozen=True)
class Provider:
    label: str
    # What it is good for, in the list of providers.
    offers: str
    base_url: str
    client: type[Client] = Client
    key_url: str = ""
    needs_key: bool = True
    note: str = ""


PROVIDERS = {
    "openrouter": Provider(
        "OpenRouter",
        "Answer, search and ranking models of many companies with one key, some free",
        "https://openrouter.ai/api/v1",
        OpenRouter,
        "https://openrouter.ai/keys",
    ),
    "openai": Provider(
        "OpenAI",
        "Answer and search models",
        "https://api.openai.com/v1",
        key_url="https://platform.openai.com/api-keys",
    ),
    "anthropic": Provider(
        "Anthropic",
        "Answer models",
        "https://api.anthropic.com/v1",
        Anthropic,
        "https://platform.claude.com/settings/keys",
        note="These models ignore the temperature, Top P and penalties of an assistant.",
    ),
    "gemini": Provider(
        "Google Gemini",
        "Answer and search models",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        Gemini,
        "https://aistudio.google.com/apikey",
    ),
    "mistral": Provider(
        "Mistral",
        "Answer and search models",
        "https://api.mistral.ai/v1",
        Mistral,
        "https://console.mistral.ai/api-keys",
    ),
    "cohere": Provider(
        "Cohere",
        "Answer, search and ranking models",
        "https://api.cohere.com",
        Cohere,
        "https://dashboard.cohere.com/api-keys",
    ),
    "deepseek": Provider(
        "DeepSeek",
        "Answer models",
        "https://api.deepseek.com/v1",
        key_url="https://platform.deepseek.com/api_keys",
    ),
    "groq": Provider(
        "Groq",
        "Answer models",
        "https://api.groq.com/openai/v1",
        key_url="https://console.groq.com/keys",
    ),
    "voyage": Provider(
        "Voyage AI",
        "Search and ranking models",
        "https://api.voyageai.com/v1",
        Voyage,
        "https://dashboard.voyageai.com",
    ),
    "jina": Provider(
        "Jina AI",
        "Search and ranking models",
        "https://api.jina.ai/v1",
        Jina,
        "https://jina.ai/api-dashboard",
    ),
    "ollama": Provider(
        "Ollama",
        "Models on your own machine",
        "http://host.docker.internal:11434/v1",
        Local,
        needs_key=False,
        note="Set the context length in Ollama to 16,000 or more. With less, it drops passages"
        " without saying so." + _LOCAL,
    ),
    "lmstudio": Provider(
        "LM Studio",
        "Models on your own machine",
        "http://host.docker.internal:1234/v1",
        Local,
        needs_key=False,
        note="Start the local server in LM Studio first." + _LOCAL,
    ),
    "vllm": Provider(
        "vLLM",
        "Models on your own server",
        "http://host.docker.internal:8000/v1",
        Local,
        needs_key=False,
        note="One vLLM server runs one model. Add a connection for each." + _LOCAL,
    ),
    "compatible": Provider(
        "Other OpenAI-compatible service",
        "Any service that follows the OpenAI API format",
        "",
        Local,
        needs_key=False,
        note="Its documentation names the address, often called “base URL”.",
    ),
}
