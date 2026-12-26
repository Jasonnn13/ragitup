CREATE TABLE provider (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    api_key_encrypted BLOB NOT NULL
) STRICT;

CREATE TABLE default_model (
    type TEXT PRIMARY KEY CHECK (type IN ('llm', 'embedding', 'rerank')),
    provider_id INTEGER NOT NULL REFERENCES provider (id) ON DELETE CASCADE,
    model TEXT NOT NULL
) STRICT;
