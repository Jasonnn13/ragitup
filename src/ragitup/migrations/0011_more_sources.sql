ALTER TABLE source
    DROP CONSTRAINT source_kind_check,
    ADD CONSTRAINT source_kind_check CHECK (kind IN ('sitemap', 'links', 'notion')),
    -- The most pages that are read.
    ADD COLUMN page_limit INTEGER NOT NULL DEFAULT 2000;
