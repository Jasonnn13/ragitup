-- Search ignores files that are turned off. Their passages stay as they are.
ALTER TABLE document ADD COLUMN enabled BOOLEAN NOT NULL DEFAULT TRUE;
