-- What the answer model writes for each passage. It is only used to find the passage.
ALTER TABLE knowledge_base
    -- How many. 0 means none.
    ADD COLUMN write_keywords SMALLINT NOT NULL DEFAULT 0,
    ADD COLUMN write_questions SMALLINT NOT NULL DEFAULT 0,
    ADD COLUMN write_summary BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE chunk
    ADD COLUMN keywords TEXT NOT NULL DEFAULT '',
    -- One on each line.
    ADD COLUMN questions TEXT NOT NULL DEFAULT '',
    ADD COLUMN summary TEXT NOT NULL DEFAULT '';

-- What was already written for a text, so that the answer model is never paid twice for it.
CREATE TABLE written_extras (
    document_id BIGINT NOT NULL REFERENCES document (id) ON DELETE CASCADE,
    -- A hash of the model, the request and the text.
    key TEXT NOT NULL,
    keywords TEXT NOT NULL,
    questions TEXT NOT NULL,
    summary TEXT NOT NULL,
    PRIMARY KEY (document_id, key)
);
