# 0021: The search model can change while a knowledge base has no passages

- **Status:** accepted
- **Context:** [0011](0011-fixed-embedding-model.md) fixed the embedding model when a knowledge base is created. When that model stops working before the first file is ready, the knowledge base is useless, and changing the default model does not help.
- **Decision:** The model can be changed as long as the knowledge base has no passages and no file is being processed. All its files are then processed again. After that it stays fixed. RAGFlow has the same rule.
- **Why:** Without passages there are no vectors that would have to match, so nothing can be half converted.
- **Rejected alternatives:**
  - **Always follow the default model until the first passage:** the model of a knowledge base would change without anyone asking for it.
  - **Change it at any time and embed everything again:** still rejected for the reason given in 0011.
- **Consequences:** With passages, a builder still has to create a new knowledge base to use another model.
