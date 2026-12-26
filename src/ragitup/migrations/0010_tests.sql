CREATE TABLE test_question (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assistant_id INTEGER NOT NULL REFERENCES assistant (id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    expected TEXT NOT NULL,
    -- By name, so it still counts after the file was deleted and uploaded again. Empty: any file.
    document_name TEXT NOT NULL
) STRICT;
CREATE INDEX test_question_assistant ON test_question (assistant_id);

CREATE TABLE test_run (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assistant_id INTEGER NOT NULL REFERENCES assistant (id) ON DELETE CASCADE,
    started_at INTEGER NOT NULL DEFAULT (unixepoch()),
    status TEXT NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'done', 'stopped', 'failed')),
    message TEXT NOT NULL DEFAULT ''
) STRICT;
CREATE INDEX test_run_assistant ON test_run (assistant_id);

-- The test is copied, so an old result stays readable after the test is changed or deleted.
CREATE TABLE test_result (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES test_run (id) ON DELETE CASCADE,
    test_id INTEGER REFERENCES test_question (id) ON DELETE SET NULL,
    question TEXT NOT NULL,
    expected TEXT NOT NULL,
    document_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'checked', 'failed')),
    answer TEXT NOT NULL DEFAULT '',
    -- NULL: not checked.
    file_found INTEGER,
    correct INTEGER,
    -- Why the answer is right or wrong, or why the check failed.
    reason TEXT NOT NULL DEFAULT ''
) STRICT;
CREATE INDEX test_result_run ON test_result (run_id);
CREATE INDEX test_result_test ON test_result (test_id);
