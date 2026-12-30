-- A thorough answer searches several times. The first search has the position 1.
ALTER TABLE answer_search ADD COLUMN position INTEGER NOT NULL DEFAULT 1;
-- The point IDs of passages that were found, but not given to the answer model.
ALTER TABLE answer_search ADD COLUMN left_out JSONB NOT NULL DEFAULT '[]';
ALTER TABLE answer_search DROP CONSTRAINT answer_search_message_id_key;
ALTER TABLE answer_search DROP CONSTRAINT answer_search_result_id_key;
ALTER TABLE answer_search ADD UNIQUE (message_id, position);
ALTER TABLE answer_search ADD UNIQUE (result_id, position);
