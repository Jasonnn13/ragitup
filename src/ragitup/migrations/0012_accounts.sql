-- Several accounts. The one that exists keeps all rights.
ALTER TABLE account ADD COLUMN is_admin BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE account ALTER COLUMN is_admin SET DEFAULT FALSE;
ALTER TABLE account ADD COLUMN disabled BOOLEAN NOT NULL DEFAULT FALSE;
-- Empty until the person has chosen a password.
ALTER TABLE account ALTER COLUMN password_hash DROP NOT NULL;

-- A link with which someone chooses a new password, once. An account has at most one.
CREATE TABLE account_link (
    account_id BIGINT PRIMARY KEY REFERENCES account (id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at BIGINT NOT NULL
);
