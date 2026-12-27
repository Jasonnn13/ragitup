-- Existing knowledge bases keep their way of reading and splitting files.
ALTER TABLE knowledge_base
    DROP CONSTRAINT knowledge_base_parser_check,
    ADD CONSTRAINT knowledge_base_parser_check CHECK (
        parser IN (
            'general', 'qa', 'manual', 'paper', 'book', 'laws', 'table', 'slides', 'whole'
        )
    ),
    ADD COLUMN pdf_reader TEXT NOT NULL DEFAULT 'fast' CHECK (pdf_reader IN ('fast', 'thorough')),
    -- 0 means that every heading starts a passage.
    ADD COLUMN heading_level SMALLINT NOT NULL DEFAULT 0,
    ADD COLUMN combine_sections BOOLEAN NOT NULL DEFAULT TRUE;
