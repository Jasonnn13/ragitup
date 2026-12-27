-- Existing knowledge bases keep their search results.
ALTER TABLE knowledge_base
    -- The share of the file name in the meaning of each passage, in percent.
    ADD COLUMN name_weight SMALLINT NOT NULL DEFAULT 0,
    -- Added to the score, in percent, when passages are put in order.
    ADD COLUMN priority SMALLINT NOT NULL DEFAULT 0;
