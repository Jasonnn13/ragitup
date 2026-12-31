-- The column of a table from which each row gets its value. Empty for labels of whole files.
ALTER TABLE label ADD COLUMN from_column TEXT NOT NULL DEFAULT '';
-- Whether the passages also contain the text of this column.
ALTER TABLE label ADD COLUMN searched BOOLEAN NOT NULL DEFAULT TRUE;
-- The names of the columns that were found in the tables of a file, one on each line.
ALTER TABLE document ADD COLUMN columns TEXT NOT NULL DEFAULT '';
-- The values of a table row by the ID of their label. Empty text means that its cell has none.
ALTER TABLE chunk ADD COLUMN labels JSONB NOT NULL DEFAULT '{}';
