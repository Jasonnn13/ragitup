ALTER TABLE knowledge_base
    -- How many pictures of a file are described. 0 means none.
    ADD COLUMN picture_limit SMALLINT NOT NULL DEFAULT 0,
    -- Added to the instructions of the picture model.
    ADD COLUMN picture_prompt TEXT NOT NULL DEFAULT '';

-- What was already written about a picture, so that the picture model is never paid twice for it.
CREATE TABLE described_picture (
    document_id BIGINT NOT NULL REFERENCES document (id) ON DELETE CASCADE,
    -- A hash of the model, the request and the picture.
    key TEXT NOT NULL,
    -- Empty if the model said that the picture shows nothing that matters.
    text TEXT NOT NULL,
    PRIMARY KEY (document_id, key)
);
