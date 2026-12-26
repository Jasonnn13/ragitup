-- Several connections, to any provider in providers/catalog.py.
-- AUTOINCREMENT: models are stored as "connection ID:model", so an ID must never be used again.
CREATE TABLE new_provider (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    base_url TEXT NOT NULL,
    -- NULL: a model server without a key, such as Ollama.
    api_key_encrypted BLOB
) STRICT;
INSERT INTO new_provider (id, kind, name, base_url, api_key_encrypted)
SELECT id, 'openrouter', name, 'https://openrouter.ai/api/v1', api_key_encrypted FROM provider;

CREATE TABLE new_default_model (
    type TEXT PRIMARY KEY CHECK (type IN ('llm', 'embedding', 'rerank')),
    model TEXT NOT NULL
) STRICT;
INSERT INTO new_default_model (type, model)
SELECT type, provider_id || ':' || model FROM default_model;

DROP TABLE default_model;
DROP TABLE provider;
ALTER TABLE new_provider RENAME TO provider;
ALTER TABLE new_default_model RENAME TO default_model;

-- Until now there was only one connection, and its ID was always 1.
UPDATE knowledge_base SET embedding_model = '1:' || embedding_model;
UPDATE assistant SET llm = '1:' || llm WHERE llm <> '';
UPDATE assistant SET rerank_model = '1:' || rerank_model WHERE rerank_model <> '';

-- Models that a provider offers but does not list, entered by hand.
CREATE TABLE provider_model (
    provider_id INTEGER NOT NULL REFERENCES provider (id) ON DELETE CASCADE,
    type TEXT NOT NULL CHECK (type IN ('llm', 'embedding', 'rerank')),
    model TEXT NOT NULL,
    PRIMARY KEY (provider_id, type, model)
) STRICT;
