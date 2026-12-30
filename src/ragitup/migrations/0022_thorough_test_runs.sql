-- Whether the tests of a run get thorough answers.
ALTER TABLE test_run ADD COLUMN thorough BOOLEAN NOT NULL DEFAULT FALSE;
