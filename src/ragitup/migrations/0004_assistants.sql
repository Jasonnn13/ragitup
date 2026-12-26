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
) STRICT;
CREATE INDEX conversation_assistant ON conversation (assistant_id);

-- One question with its answer.
CREATE TABLE message (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversation (id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    unanswered INTEGER NOT NULL,
    created_at INTEGER NOT NULL DEFAULT (unixepoch())
) STRICT;
CREATE INDEX message_conversation ON message (conversation_id);

-- The text is copied, so a source stays readable after its passage is changed or deleted.
CREATE TABLE citation (
    message_id INTEGER NOT NULL REFERENCES message (id) ON DELETE CASCADE,
    number INTEGER NOT NULL,
    chunk_id INTEGER REFERENCES chunk (id) ON DELETE SET NULL,
    document_name TEXT NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY (message_id, number)
) STRICT;
CREATE INDEX citation_chunk ON citation (chunk_id);
