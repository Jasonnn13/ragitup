-- Whether people may choose an answer that searches several times, and at most how often it does.
ALTER TABLE assistant ADD COLUMN allow_thorough BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE assistant ADD COLUMN max_searches INTEGER NOT NULL DEFAULT 5;
-- Added to the instructions of such answers.
ALTER TABLE assistant ADD COLUMN thorough_prompt TEXT NOT NULL DEFAULT '';
-- Throws out passages that do not help. Empty: all are used.
ALTER TABLE assistant ADD COLUMN filter_model TEXT NOT NULL DEFAULT '';
