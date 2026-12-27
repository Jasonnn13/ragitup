-- Existing knowledge bases keep their way of reading and splitting files.
ALTER TABLE knowledge_base
    ADD COLUMN skip_page_edges BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN skip_contents BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN tables_apart BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN table_context SMALLINT NOT NULL DEFAULT 50;

-- Such as "1-10, 15". Empty means all pages.
ALTER TABLE document ADD COLUMN pages TEXT NOT NULL DEFAULT '';
