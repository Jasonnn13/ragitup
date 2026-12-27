-- After this many days without a new question, a conversation is deleted. 0: never.
ALTER TABLE assistant ADD COLUMN keep_days INTEGER NOT NULL DEFAULT 0;
