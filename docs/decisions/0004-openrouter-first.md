# 0004: OpenRouter as the first model provider

- **Status:** superseded by [0018](0018-model-providers-over-http.md)
- **Context:** The first version needs a chat model, an embedding model and a rerank model. Supporting several providers at once would slow it down.
- **Decision:** Support only OpenRouter in the first version. Call its HTTP API through one adapter.
- **Why:** One API key covers all three model types. In December 2026 OpenRouter listed 43 embedding models and 14 rerank models, some of them free. Its chat API follows the OpenAI format, so the adapter can later serve other OpenAI-compatible providers.
- **Rejected alternatives:**
  - **OpenAI, Anthropic, Google Gemini and Ollama from the start:** more adapters and keys to test, with no benefit to the first version.
  - **A multi-provider library such as LiteLLM:** an extra dependency for a single provider. Reconsider it when a provider needs its own API format.
- **Consequences:** Document text and questions pass through OpenRouter and the company that runs the chosen model. Fully local models are not possible until another provider is added.
