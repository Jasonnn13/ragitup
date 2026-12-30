-- The answer model of a run. Empty for runs from before this was recorded.
ALTER TABLE test_run ADD COLUMN llm TEXT NOT NULL DEFAULT '';
