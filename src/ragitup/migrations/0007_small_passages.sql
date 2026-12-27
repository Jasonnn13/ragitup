-- In tokens. 0 means that only whole passages are searched.
ALTER TABLE knowledge_base ADD COLUMN part_size SMALLINT NOT NULL DEFAULT 0;

-- A small part of a passage with an entry of its own in the search index.
CREATE TABLE chunk_part (
    point_id TEXT PRIMARY KEY,
    chunk_id BIGINT NOT NULL REFERENCES chunk (id) ON DELETE CASCADE,
    text TEXT NOT NULL
);
CREATE INDEX chunk_part_chunk ON chunk_part (chunk_id);
