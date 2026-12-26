# 0011: A knowledge base keeps its embedding model

- **Status:** superseded by [0021](0021-search-model-changes-while-empty.md)
- **Context:** Vectors from different embedding models cannot be compared, so all chunks of a knowledge base must use the same model. RAGFlow allows a change under certain conditions.
- **Decision:** A new knowledge base takes the default embedding model. It cannot be changed afterwards. Changing the default affects only new knowledge bases.
- **Why:** It needs no extra screen or state, and a builder cannot cause a large bill or a half-converted knowledge base by accident.
- **Rejected alternatives:**
  - **Change the model and embed everything again:** convenient, but search needs both sets of vectors until the work is finished.
  - **Choose the model when creating a knowledge base:** a technical question that most builders cannot answer.
- **Consequences:** To use another model, a builder creates a new knowledge base and adds the files again. If OpenRouter removes a model, the knowledge bases that use it stop working.
