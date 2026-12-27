-- Rises each time a passage is added, edited, or turned on or off. A search remembers the highest number,
-- so a passage with a higher one could not have been found at that time.
CREATE SEQUENCE chunk_revision;
ALTER TABLE chunk ADD COLUMN revision BIGINT NOT NULL DEFAULT nextval('chunk_revision');
CREATE INDEX chunk_by_revision ON chunk (revision);

-- What the search for one answer compared, to explain later why the answer is bad.
CREATE TABLE answer_search (
    message_id BIGINT UNIQUE REFERENCES message (id) ON DELETE CASCADE,
    result_id BIGINT UNIQUE REFERENCES test_result (id) ON DELETE CASCADE,
    -- The question after it was completed from the conversation.
    question TEXT NOT NULL,
    threshold DOUBLE PRECISION NOT NULL,
    candidates INTEGER NOT NULL,
    top_n INTEGER NOT NULL,
    newest_revision BIGINT NOT NULL,
    -- Best first: [point_id, score, keyword score, meaning score]. Only read as a whole.
    compared JSONB NOT NULL,
    CHECK (num_nonnulls(message_id, result_id) = 1)
);
