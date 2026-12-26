CREATE TABLE source (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    knowledge_base_id INTEGER NOT NULL REFERENCES knowledge_base (id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('sitemap', 'notion')),
    name TEXT NOT NULL,
    address TEXT NOT NULL,
    -- Only pages whose address begins with this are read. Empty means all.
    scope TEXT NOT NULL,
    token_encrypted BLOB,
    -- 0 means only when someone asks for it.
    interval_hours INTEGER NOT NULL,
    auto_process INTEGER NOT NULL,
    remove_deleted INTEGER NOT NULL,
    next_sync_at INTEGER
) STRICT;
CREATE INDEX source_knowledge_base ON source (knowledge_base_id);

CREATE TABLE sync_run (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES source (id) ON DELETE CASCADE,
    started_at INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'done', 'failed')),
    added INTEGER NOT NULL DEFAULT 0,
    changed INTEGER NOT NULL DEFAULT 0,
    removed INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT ''
) STRICT;
CREATE INDEX sync_run_source ON sync_run (source_id);

-- These describe a page that came from a source. They are empty for uploaded files.
ALTER TABLE document ADD COLUMN source_id INTEGER REFERENCES source (id) ON DELETE CASCADE;
ALTER TABLE document ADD COLUMN external_id TEXT;
ALTER TABLE document ADD COLUMN url TEXT;
ALTER TABLE document ADD COLUMN content_hash TEXT;
ALTER TABLE document ADD COLUMN version TEXT;
-- 1 means that the saved text is newer than the passages and nobody asked to process it yet.
ALTER TABLE document ADD COLUMN outdated INTEGER NOT NULL DEFAULT 0;
CREATE UNIQUE INDEX document_source ON document (source_id, external_id);
