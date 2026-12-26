-- AUTOINCREMENT: IDs are also stored in Qdrant, so a deleted ID must never be used again.
CREATE TABLE knowledge_base (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    embedding_model TEXT NOT NULL,
    parser TEXT NOT NULL DEFAULT 'general' CHECK (parser IN ('general', 'qa')),
    chunk_size INTEGER NOT NULL DEFAULT 512,
    overlap INTEGER NOT NULL DEFAULT 10,
    delimiters TEXT NOT NULL DEFAULT '\n . ? ! ;'
) STRICT;

CREATE TABLE document (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    knowledge_base_id INTEGER NOT NULL REFERENCES knowledge_base (id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    size INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'waiting'
        CHECK (status IN ('waiting', 'processing', 'ready', 'failed')),
    error TEXT
) STRICT;
CREATE INDEX document_knowledge_base ON document (knowledge_base_id);

CREATE TABLE chunk (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES document (id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    text TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    point_id TEXT NOT NULL UNIQUE
) STRICT;
CREATE INDEX chunk_document ON chunk (document_id, position);

-- A row is a document that still has to be processed. It is deleted when the work ends.
CREATE TABLE job (
    id INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES document (id) ON DELETE CASCADE,
    attempts INTEGER NOT NULL DEFAULT 0,
    run_after INTEGER NOT NULL DEFAULT 0
) STRICT;
