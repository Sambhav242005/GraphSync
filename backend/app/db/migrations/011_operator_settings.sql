-- Operator-hosted model metadata. The API key is NEVER stored in a database row:
-- SecretStore keeps it in a permission-restricted file beside the SQLite database.
CREATE TABLE operator_settings (
    id INTEGER NOT NULL PRIMARY KEY CHECK (id = 1),
    provider TEXT,
    base_url TEXT,
    model TEXT,
    key_hint TEXT,
    updated_at TEXT,
    version INTEGER NOT NULL CHECK (version > 0)
) STRICT;
