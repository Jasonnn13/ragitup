-- At most one row. Without it, nothing is sent to Langfuse.
CREATE TABLE langfuse (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    host TEXT NOT NULL,
    public_key TEXT NOT NULL,
    secret_key_encrypted BLOB NOT NULL
) STRICT;
