-- Which files an assistant may use, one condition on each line, such as "Department = HR".
ALTER TABLE assistant ADD COLUMN file_filter TEXT NOT NULL DEFAULT '';
-- Whether files that have no value for a label may be used too.
ALTER TABLE assistant ADD COLUMN filter_missing BOOLEAN NOT NULL DEFAULT FALSE;
-- The same for each search, as it was at that time.
ALTER TABLE answer_search ADD COLUMN file_filter TEXT NOT NULL DEFAULT '';
ALTER TABLE answer_search ADD COLUMN filter_missing BOOLEAN NOT NULL DEFAULT FALSE;
