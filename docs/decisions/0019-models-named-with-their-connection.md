# 0019: A model is named together with its connection

- **Status:** accepted
- **Context:** The same model can be offered by several connections, for example one key for testing and one for production. Default models, knowledge bases and assistants must each say which one they mean.
- **Decision:** Store a model as one text, `<connection ID>:<model>`, such as `1:openrouter/free`. Connection IDs are never used again. A connection cannot be deleted while something uses one of its models.
- **Why:** One value passes through search, answers and forms unchanged. Renaming a connection changes nothing else.
- **Rejected alternatives:**
  - **Two columns, connection and model, with a foreign key:** the database would enforce the link, but every form, function and setting would carry two values.
  - **The connection's name in the text, as in RAGFlow:** breaks when a connection is renamed.
- **Consequences:**
  - The app, not the database, checks that a connection is unused before deleting it.
  - Qdrant has one collection for each connection and embedding model. Collections of the first connection keep the names from before, without the connection.
