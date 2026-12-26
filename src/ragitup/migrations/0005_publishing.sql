CREATE TABLE publication (
    assistant_id INTEGER PRIMARY KEY REFERENCES assistant (id) ON DELETE CASCADE,
    -- Part of public addresses, so it must not be guessable.
    public_id TEXT NOT NULL UNIQUE,
    published INTEGER NOT NULL DEFAULT 0,
    color TEXT NOT NULL DEFAULT '#ad4f2d',
    theme TEXT NOT NULL DEFAULT 'auto' CHECK (theme IN ('auto', 'light', 'dark')),
    position TEXT NOT NULL DEFAULT 'right' CHECK (position IN ('left', 'right')),
    subtitle TEXT NOT NULL DEFAULT '',
    footer TEXT NOT NULL DEFAULT '',
    allowed_sites TEXT NOT NULL DEFAULT '',
    hourly_limit INTEGER NOT NULL DEFAULT 100
) STRICT;

CREATE TABLE discord_bot (
    assistant_id INTEGER PRIMARY KEY REFERENCES assistant (id) ON DELETE CASCADE,
    token_encrypted BLOB NOT NULL
) STRICT;

ALTER TABLE conversation ADD COLUMN channel TEXT NOT NULL DEFAULT 'dashboard'
    CHECK (channel IN ('dashboard', 'web', 'discord'));
-- Lets a visitor continue a conversation without being able to guess another one.
ALTER TABLE conversation ADD COLUMN token TEXT;
UPDATE conversation SET token = lower(hex(randomblob(16)));
CREATE UNIQUE INDEX conversation_token ON conversation (token);
