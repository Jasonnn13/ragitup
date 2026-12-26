-- What the person who asked thinks of the answer: 1 is good, -1 is bad, 0 is not rated.
ALTER TABLE message ADD COLUMN rating INTEGER NOT NULL DEFAULT 0 CHECK (rating IN (-1, 0, 1));
