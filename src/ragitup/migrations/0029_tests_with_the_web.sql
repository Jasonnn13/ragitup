-- Whether the tests of a run search the web too.
ALTER TABLE test_run ADD COLUMN search_web BOOLEAN NOT NULL DEFAULT FALSE;
