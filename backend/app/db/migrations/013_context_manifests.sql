CREATE TABLE IF NOT EXISTS context_manifests (
    project_id TEXT NOT NULL REFERENCES projects(id),
    ref TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    overlay TEXT NOT NULL DEFAULT '',
    generation INTEGER NOT NULL DEFAULT 0,
    version INTEGER NOT NULL CHECK(version > 0),
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(project_id, ref, version)
) STRICT;

CREATE TABLE IF NOT EXISTS context_subscriptions (
    project_id TEXT NOT NULL REFERENCES projects(id),
    session_id TEXT NOT NULL,
    ref TEXT NOT NULL,
    delivered_version INTEGER NOT NULL DEFAULT 0,
    acked_version INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(project_id, session_id, ref)
) STRICT;

CREATE TABLE IF NOT EXISTS context_deltas (
    project_id TEXT NOT NULL REFERENCES projects(id),
    session_id TEXT NOT NULL,
    ref TEXT NOT NULL,
    from_version INTEGER NOT NULL,
    to_version INTEGER NOT NULL CHECK(to_version > 0),
    payload_json TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('pending','delivered','acked')),
    created_at TEXT NOT NULL,
    PRIMARY KEY(project_id, session_id, ref, to_version)
) STRICT;

CREATE INDEX IF NOT EXISTS context_manifests_scope ON context_manifests(project_id, ref, commit_sha);
