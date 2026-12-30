CREATE TABLE telegram_bot (
    assistant_id BIGINT PRIMARY KEY REFERENCES assistant (id) ON DELETE CASCADE,
    token_encrypted BYTEA NOT NULL
);

ALTER TABLE conversation DROP CONSTRAINT conversation_channel_check;
ALTER TABLE conversation ADD CONSTRAINT conversation_channel_check
    CHECK (channel IN ('dashboard', 'web', 'discord', 'telegram', 'api'));
