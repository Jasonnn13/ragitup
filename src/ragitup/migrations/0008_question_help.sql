-- What the answer model does with a question before the search.
ALTER TABLE assistant
    ADD COLUMN find_keywords BOOLEAN NOT NULL DEFAULT FALSE,
    -- Such as "English, German". Empty means that questions are not translated.
    ADD COLUMN languages TEXT NOT NULL DEFAULT '';
