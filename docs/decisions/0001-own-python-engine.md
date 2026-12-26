# 0001: Build our own RAG engine in Python

- **Status:** accepted
- **Context:** RagItUp needs parsing, chunking, indexing, retrieval and answer generation. RAGFlow already provides these and exposes them through an API. RagItUp is a personal project and a proof of concept.
- **Decision:** Write our own engine in Python. Use RAGFlow as a reference for features and settings, not as a backend.
- **Why:** The project is a proof of concept, so one small codebase that is easy to change matters more than having every feature early.
- **Rejected alternatives:**
  - **RAGFlow as the backend:** gives the full pipeline early, but it is heavy to run. Its suggested starting point is 4 CPU cores, 16 GB of RAM and 50 GB of disk.
- **Consequences:** Parsing and retrieval quality become our responsibility. RAGFlow's settings have to be implemented one at a time, so the first version covers only some of them.
