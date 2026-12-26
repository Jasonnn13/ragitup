# 0003: Users supply their own model API keys

- **Status:** accepted
- **Context:** Answers and embeddings need paid or local models. Someone has to pay for them and choose which to use.
- **Decision:** Users add their own provider API keys and set a default model for each model type, as in RAGFlow.
- **Why:** It matches self-hosting, needs no billing, and leaves the choice of provider open, including free local models.
- **Rejected alternatives:**
  - **Model usage included by RagItUp:** needs billing and a shared key, which does not fit a self-hosted proof of concept.
- **Consequences:** Nothing works until a provider is connected, so setup must guide the admin through it first. Keys must be encrypted when stored and never logged. Changing the embedding model of an existing knowledge base can require indexing it again.
