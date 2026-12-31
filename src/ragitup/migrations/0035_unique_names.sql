-- Two requests at the same moment could both find a name free.
UPDATE knowledge_base SET name = btrim(regexp_replace(name, '\s+', ' ', 'g'));
UPDATE assistant SET name = btrim(regexp_replace(name, '\s+', ' ', 'g'));

-- The oldest keeps its name. The others get a number, as in "Handbook (2)".
DO $$
DECLARE
    kind TEXT;
    item RECORD;
    wanted TEXT;
    number INTEGER;
    taken BOOLEAN;
BEGIN
    FOREACH kind IN ARRAY ARRAY['knowledge_base', 'assistant'] LOOP
        FOR item IN EXECUTE format('SELECT * FROM %I ORDER BY id', kind) LOOP
            wanted := item.name;
            number := 1;
            LOOP
                EXECUTE format(
                    'SELECT EXISTS (SELECT FROM %I WHERE lower(name) = lower($1)'
                    ' AND is_public = $2 AND (is_public OR owner_id = $3)'
                    ' AND (id < $4 OR (id > $4 AND $5)))',
                    kind
                ) INTO taken USING wanted, item.is_public, item.owner_id, item.id, number > 1;
                EXIT WHEN NOT taken;
                number := number + 1;
                wanted := left(item.name, 94) || ' (' || number || ')';
            END LOOP;
            IF number > 1 THEN
                EXECUTE format('UPDATE %I SET name = $1 WHERE id = $2', kind) USING wanted, item.id;
            END IF;
        END LOOP;
    END LOOP;
END
$$;

-- Everyone sees public names. A private name may only be refused to its owner, or the refusal
-- would reveal it.
CREATE UNIQUE INDEX knowledge_base_public_name ON knowledge_base (lower(name)) WHERE is_public;
CREATE UNIQUE INDEX knowledge_base_private_name ON knowledge_base (owner_id, lower(name))
    WHERE NOT is_public;
CREATE UNIQUE INDEX assistant_public_name ON assistant (lower(name)) WHERE is_public;
CREATE UNIQUE INDEX assistant_private_name ON assistant (owner_id, lower(name))
    WHERE NOT is_public;
