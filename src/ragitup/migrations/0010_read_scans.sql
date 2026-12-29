-- Whether the text in pictures of scanned PDF pages is read.
ALTER TABLE knowledge_base
    ADD COLUMN read_scans BOOLEAN NOT NULL DEFAULT TRUE;
