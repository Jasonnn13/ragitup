ALTER TABLE source
    DROP CONSTRAINT source_kind_check,
    ADD CONSTRAINT source_kind_check CHECK (kind IN ('sitemap', 'links', 'notion', 'github')),
    -- The most pages that are read.
    ADD COLUMN page_limit INTEGER NOT NULL DEFAULT 2000;

-- Files on Notion pages are read now, so the next sync has to look at every page again.
UPDATE document SET version = NULL
    WHERE source_id IN (SELECT id FROM source WHERE kind = 'notion');
