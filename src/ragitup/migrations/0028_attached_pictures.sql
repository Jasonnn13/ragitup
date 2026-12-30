-- Describes pictures that people attach. Empty: the default picture model.
ALTER TABLE assistant ADD COLUMN picture_model TEXT NOT NULL DEFAULT '';
