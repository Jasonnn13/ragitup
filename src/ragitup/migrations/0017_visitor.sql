-- What a website calls the person who asks. Anyone can change it, so it proves nothing.
ALTER TABLE conversation ADD COLUMN visitor TEXT NOT NULL DEFAULT '';
