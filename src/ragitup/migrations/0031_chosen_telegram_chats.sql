-- Whether only the chats in telegram_chat get answers.
ALTER TABLE telegram_bot ADD COLUMN only_chosen BOOLEAN NOT NULL DEFAULT FALSE;
CREATE TABLE telegram_chat (
    assistant_id BIGINT NOT NULL REFERENCES telegram_bot (assistant_id) ON DELETE CASCADE,
    -- Telegram's ID of a person, or a negative one of a group.
    chat_id BIGINT NOT NULL,
    -- As it was when the chat was chosen. Only for display.
    name TEXT NOT NULL,
    PRIMARY KEY (assistant_id, chat_id)
);
