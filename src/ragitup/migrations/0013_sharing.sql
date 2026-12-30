-- Private content opens only for its owner, public content for everyone with an account.
ALTER TABLE knowledge_base
    ADD COLUMN owner_id BIGINT REFERENCES account (id),
    ADD COLUMN is_public BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN avatar TEXT NOT NULL DEFAULT '',
    ADD COLUMN description TEXT NOT NULL DEFAULT '',
    -- Empty: the answer model writes in the language of the passage.
    ADD COLUMN language TEXT NOT NULL DEFAULT '';
ALTER TABLE assistant
    ADD COLUMN owner_id BIGINT REFERENCES account (id),
    ADD COLUMN is_public BOOLEAN NOT NULL DEFAULT FALSE;

UPDATE knowledge_base SET owner_id = (SELECT id FROM account ORDER BY NOT is_admin, id LIMIT 1);
UPDATE assistant SET owner_id = (SELECT id FROM account ORDER BY NOT is_admin, id LIMIT 1);
ALTER TABLE knowledge_base ALTER COLUMN owner_id SET NOT NULL;
ALTER TABLE assistant ALTER COLUMN owner_id SET NOT NULL;
CREATE INDEX knowledge_base_owner ON knowledge_base (owner_id);
CREATE INDEX assistant_owner ON assistant (owner_id);

-- A name that is taken would reveal the private content of someone else.
DROP INDEX knowledge_base_name;
DROP INDEX assistant_name;

-- What an assistant answers from. A knowledge base that becomes private leaves the assistants
-- of others, and those that others can open, at once.
CREATE VIEW assistant_knowledge AS
SELECT assistant_id, knowledge_base_id
FROM assistant_knowledge_base
JOIN assistant ON assistant.id = assistant_id
JOIN knowledge_base ON knowledge_base.id = knowledge_base_id
WHERE knowledge_base.is_public
    OR (knowledge_base.owner_id = assistant.owner_id AND NOT assistant.is_public);
