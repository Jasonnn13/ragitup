# 0006: Qdrant for knowledge search

- **Status:** accepted
- **Context:** Hybrid search needs both vector search and keyword search over chunks, limited to the knowledge bases an assistant may use. RAGFlow uses a search engine such as Elasticsearch or Infinity for this.
- **Decision:** Use a self-hosted Qdrant server, version 1.21 or later. It holds each chunk's embedding, its text and the fields needed for filtering. Vector search uses the embedding, and keyword search uses Qdrant's full-text index with BM25 scoring.
- **Why:** One service covers both kinds of search and filters by knowledge base. It is open source (Apache-2.0), runs as one container and has a maintained Python client.
- **Rejected alternatives:**
  - **Elasticsearch or Infinity:** heavier to run than a proof of concept needs.
  - **SQLite with FTS5 and sqlite-vec:** no extra service, and fast enough in a test (about 80 ms over 20,000 chunks, 390 ms over 100,000). It compares every vector, so it slows down as content grows.
  - **Qdrant's local mode inside the Python client:** no server needed, but it is meant for tests and up to about 20,000 chunks. With client 1.21.0 it also rejects keyword indexes that use stemming or stopwords.
- **Consequences:** The app depends on a second service, so it is started with Docker Compose. Search tests need a running Qdrant server. Qdrant and the app database can get out of step, so the app database decides which chunks are valid (see [architecture](../architecture.md#how-a-document-becomes-searchable)). Backups must include both.
