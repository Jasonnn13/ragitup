# 0015: A data source belongs to one knowledge base

- **Status:** accepted
- **Context:** RAGFlow has reusable connections that are linked to one or more knowledge bases. The roadmap planned the same: a connection, and a link with its own settings.
- **Decision:** A source is created inside a knowledge base and fills only that one. Credentials, scope, interval and all other settings are stored with the source.
- **Why:** The builder fills in one form instead of two, and always sees which knowledge a source feeds. A page has exactly one document, so changes and deletions need no counting of links.
- **Rejected alternatives:**
  - **Shared connections with links:** useful when several knowledge bases read the same workspace, but it adds a second screen and a second place for settings.
- **Consequences:** To use one website or Notion workspace in two knowledge bases, add it twice. Its pages are then downloaded and embedded twice. An assistant can use several knowledge bases, so this is rarely needed.
