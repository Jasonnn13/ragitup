-- At most one row. Without it, nobody can search the web.
CREATE TABLE tavily (
    id BIGINT PRIMARY KEY CHECK (id = 1),
    api_key_encrypted BYTEA NOT NULL
);

ALTER TABLE assistant ADD COLUMN allow_web BOOLEAN NOT NULL DEFAULT FALSE;

-- What was sent to Tavily. Empty if the person did not choose to search the web.
ALTER TABLE message ADD COLUMN web_question TEXT NOT NULL DEFAULT '';

-- The address, if the passage is from a web page.
ALTER TABLE citation ADD COLUMN url TEXT NOT NULL DEFAULT '';
