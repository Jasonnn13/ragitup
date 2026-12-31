-- One vector for each passage, as numbers of 4 bytes, and the search model that made them.
-- Empty until the files of a conversation are too long to be used as a whole.
ALTER TABLE attached_file ADD COLUMN embedding_model TEXT NOT NULL DEFAULT '';
ALTER TABLE attached_file ADD COLUMN vectors BYTEA NOT NULL DEFAULT '';

-- Whether the answer model was given only the passages of the files that fit the question.
ALTER TABLE message ADD COLUMN files_in_part BOOLEAN NOT NULL DEFAULT FALSE;
