ALTER TABLE sessions ADD COLUMN auth_method TEXT NOT NULL DEFAULT 'PASSWORD'
    CHECK (auth_method IN ('PASSWORD', 'GOOGLE'));

CREATE TABLE google_identities (
    subject TEXT PRIMARY KEY CHECK (length(subject) BETWEEN 1 AND 255),
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE
) STRICT;

CREATE TABLE google_login_challenges (
    nonce_hash TEXT PRIMARY KEY,
    browser_hash TEXT NOT NULL,
    session_hash TEXT REFERENCES sessions(token_hash) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL
) STRICT;

CREATE INDEX google_challenges_by_expiration ON google_login_challenges(expires_at);
CREATE INDEX google_challenges_by_session ON google_login_challenges(session_hash);
