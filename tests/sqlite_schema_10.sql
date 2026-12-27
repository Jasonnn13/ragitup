-- The tables of the last version that used SQLite.
CREATE TABLE account (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL
) STRICT;
CREATE TABLE session (
    token_hash TEXT PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES account (id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL
) STRICT;
CREATE TABLE knowledge_base (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    embedding_model TEXT NOT NULL,
    parser TEXT NOT NULL DEFAULT 'general' CHECK (parser IN ('general', 'qa')),
    chunk_size INTEGER NOT NULL DEFAULT 512,
    overlap INTEGER NOT NULL DEFAULT 10,
    delimiters TEXT NOT NULL DEFAULT '\n . ? ! ;'
) STRICT;
CREATE TABLE document (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    knowledge_base_id INTEGER NOT NULL REFERENCES knowledge_base (id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    size INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'waiting'
        CHECK (status IN ('waiting', 'processing', 'ready', 'failed')),
    error TEXT
, source_id INTEGER REFERENCES source (id) ON DELETE CASCADE, external_id TEXT, url TEXT, content_hash TEXT, version TEXT, outdated INTEGER NOT NULL DEFAULT 0) STRICT;
CREATE INDEX document_knowledge_base ON document (knowledge_base_id);
CREATE TABLE chunk (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES document (id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    text TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    point_id TEXT NOT NULL UNIQUE
) STRICT;
CREATE INDEX chunk_document ON chunk (document_id, position);
CREATE TABLE job (
    id INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES document (id) ON DELETE CASCADE,
    attempts INTEGER NOT NULL DEFAULT 0,
    run_after INTEGER NOT NULL DEFAULT 0
) STRICT;
CREATE TABLE assistant (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    avatar TEXT NOT NULL,
    description TEXT NOT NULL,
    greeting TEXT NOT NULL,
    purpose TEXT NOT NULL,
    tone TEXT NOT NULL,
    -- Empty: use the default model.
    llm TEXT NOT NULL,
    rerank_model TEXT NOT NULL,
    rerank INTEGER NOT NULL,
    -- NULL: let the model decide.
    temperature REAL,
    top_p REAL,
    presence_penalty REAL,
    frequency_penalty REAL,
    system_prompt TEXT NOT NULL,
    variables TEXT NOT NULL,
    empty_reply TEXT NOT NULL,
    show_citations INTEGER NOT NULL,
    multi_turn INTEGER NOT NULL,
    threshold INTEGER NOT NULL,
    keyword_weight INTEGER NOT NULL,
    candidates INTEGER NOT NULL,
    top_n INTEGER NOT NULL
) STRICT;
CREATE TABLE assistant_knowledge_base (
    assistant_id INTEGER NOT NULL REFERENCES assistant (id) ON DELETE CASCADE,
    knowledge_base_id INTEGER NOT NULL REFERENCES knowledge_base (id) ON DELETE CASCADE,
    PRIMARY KEY (assistant_id, knowledge_base_id)
) STRICT;
CREATE INDEX assistant_knowledge_base_base ON assistant_knowledge_base (knowledge_base_id);
CREATE TABLE conversation (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assistant_id INTEGER NOT NULL REFERENCES assistant (id) ON DELETE CASCADE,
    created_at INTEGER NOT NULL DEFAULT (unixepoch())
, channel TEXT NOT NULL DEFAULT 'dashboard'
    CHECK (channel IN ('dashboard', 'web', 'discord')), token TEXT) STRICT;
CREATE INDEX conversation_assistant ON conversation (assistant_id);
CREATE TABLE message (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversation (id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    unanswered INTEGER NOT NULL,
    created_at INTEGER NOT NULL DEFAULT (unixepoch())
, rating INTEGER NOT NULL DEFAULT 0 CHECK (rating IN (-1, 0, 1))) STRICT;
CREATE INDEX message_conversation ON message (conversation_id);
CREATE TABLE citation (
    message_id INTEGER NOT NULL REFERENCES message (id) ON DELETE CASCADE,
    number INTEGER NOT NULL,
    chunk_id INTEGER REFERENCES chunk (id) ON DELETE SET NULL,
    document_name TEXT NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY (message_id, number)
) STRICT;
CREATE INDEX citation_chunk ON citation (chunk_id);
CREATE TABLE publication (
    assistant_id INTEGER PRIMARY KEY REFERENCES assistant (id) ON DELETE CASCADE,
    -- Part of public addresses, so it must not be guessable.
    public_id TEXT NOT NULL UNIQUE,
    published INTEGER NOT NULL DEFAULT 0,
    color TEXT NOT NULL DEFAULT '#ad4f2d',
    theme TEXT NOT NULL DEFAULT 'auto' CHECK (theme IN ('auto', 'light', 'dark')),
    position TEXT NOT NULL DEFAULT 'right' CHECK (position IN ('left', 'right')),
    subtitle TEXT NOT NULL DEFAULT '',
    footer TEXT NOT NULL DEFAULT '',
    allowed_sites TEXT NOT NULL DEFAULT '',
    hourly_limit INTEGER NOT NULL DEFAULT 100
) STRICT;
CREATE TABLE discord_bot (
    assistant_id INTEGER PRIMARY KEY REFERENCES assistant (id) ON DELETE CASCADE,
    token_encrypted BLOB NOT NULL
) STRICT;
CREATE UNIQUE INDEX conversation_token ON conversation (token);
CREATE TABLE source (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    knowledge_base_id INTEGER NOT NULL REFERENCES knowledge_base (id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('sitemap', 'notion')),
    name TEXT NOT NULL,
    address TEXT NOT NULL,
    -- Only pages whose address begins with this are read. Empty means all.
    scope TEXT NOT NULL,
    token_encrypted BLOB,
    -- 0 means only when someone asks for it.
    interval_hours INTEGER NOT NULL,
    auto_process INTEGER NOT NULL,
    remove_deleted INTEGER NOT NULL,
    next_sync_at INTEGER
) STRICT;
CREATE INDEX source_knowledge_base ON source (knowledge_base_id);
CREATE TABLE sync_run (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES source (id) ON DELETE CASCADE,
    started_at INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'done', 'failed')),
    added INTEGER NOT NULL DEFAULT 0,
    changed INTEGER NOT NULL DEFAULT 0,
    removed INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT ''
) STRICT;
CREATE INDEX sync_run_source ON sync_run (source_id);
CREATE UNIQUE INDEX document_source ON document (source_id, external_id);
CREATE TABLE "provider" (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    base_url TEXT NOT NULL,
    -- NULL: a model server without a key, such as Ollama.
    api_key_encrypted BLOB
) STRICT;
CREATE TABLE "default_model" (
    type TEXT PRIMARY KEY CHECK (type IN ('llm', 'embedding', 'rerank')),
    model TEXT NOT NULL
) STRICT;
CREATE TABLE provider_model (
    provider_id INTEGER NOT NULL REFERENCES provider (id) ON DELETE CASCADE,
    type TEXT NOT NULL CHECK (type IN ('llm', 'embedding', 'rerank')),
    model TEXT NOT NULL,
    PRIMARY KEY (provider_id, type, model)
) STRICT;
CREATE TABLE langfuse (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    host TEXT NOT NULL,
    public_key TEXT NOT NULL,
    secret_key_encrypted BLOB NOT NULL
) STRICT;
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
PRAGMA user_version = 10;
