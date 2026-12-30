-- What a bot does for every question, if its assistant allows it at all.
ALTER TABLE discord_bot ADD COLUMN thorough BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE discord_bot ADD COLUMN search_web BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE telegram_bot ADD COLUMN thorough BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE telegram_bot ADD COLUMN search_web BOOLEAN NOT NULL DEFAULT FALSE;
