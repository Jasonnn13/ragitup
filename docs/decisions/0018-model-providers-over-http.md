# 0018: Many model providers over plain HTTP

- **Status:** accepted
- **Context:** Builders should be able to use the providers they already have, and local models. [0004](0004-openrouter-first.md) allowed OpenRouter only and said to reconsider a library when a provider needs its own API format. Anthropic, Cohere, Voyage and Jina do.
- **Decision:** Keep our own adapter over httpx. One class speaks the OpenAI API format. A provider that differs gets a subclass with only the differences. A catalog lists the providers, and "Other OpenAI-compatible service" covers the rest.
- **Why:** Search, ranking and streamed answers are the only three things we need, and the differences fit in one small file. There is no new dependency, and errors read the same for all providers.
- **Rejected alternatives:**
  - **LiteLLM:** covers more providers, but is a large, fast-changing dependency for three calls.
  - **The SDK of each provider:** many dependencies with different errors, timeouts and streaming.
  - **Anthropic through its OpenAI-compatible endpoint:** meant for trying out models, not for lasting use.
- **Consequences:**
  - We have to follow changes in these APIs ourselves.
  - Most providers do not say what a model is for, so its type is read from its name. A model that is missing for this reason can be added by hand.
  - Voyage and Jina have no usable list, so ours is fixed and has to be updated.
  - Addresses in the private network are allowed, because local models are there. Only the signed-in admin can enter one. Link-local and cloud metadata addresses are refused when a connection is saved, but not checked again for each request. Redirects are not followed, and a saved key is not sent to a changed address.
