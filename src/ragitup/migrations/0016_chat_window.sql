ALTER TABLE publication
    -- Empty: the name of the assistant.
    ADD COLUMN title TEXT NOT NULL DEFAULT '',
    ADD COLUMN footer_link TEXT NOT NULL DEFAULT '',
    ADD COLUMN hide_picture BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN whole_answers BOOLEAN NOT NULL DEFAULT FALSE,
    -- The colors below count only if this is set. Otherwise the theme decides.
    ADD COLUMN own_colors BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN background TEXT NOT NULL DEFAULT '#faf9f5',
    ADD COLUMN text_color TEXT NOT NULL DEFAULT '#1f1e1b',
    ADD COLUMN header_color TEXT NOT NULL DEFAULT '#ebe6da',
    ADD COLUMN footer_color TEXT NOT NULL DEFAULT '#ebe6da';
