CREATE TABLE verification_runs (
    project_id TEXT NOT NULL,
    id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    attempt_id TEXT,
    reused_from TEXT,
    record TEXT NOT NULL CHECK (json_valid(record)),
    PRIMARY KEY(project_id, id),
    FOREIGN KEY(project_id, snapshot_id) REFERENCES snapshots(project_id, id),
    FOREIGN KEY(project_id, attempt_id) REFERENCES attempts(project_id, id),
    FOREIGN KEY(project_id, reused_from) REFERENCES verification_runs(project_id, id)
) STRICT;

CREATE INDEX verification_revision ON verification_runs(project_id, snapshot_id);
CREATE INDEX verification_attempt ON verification_runs(project_id, attempt_id);

CREATE TABLE verification_artifacts (
    project_id TEXT NOT NULL,
    id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('log', 'png')),
    digest TEXT NOT NULL CHECK(length(digest) = 64),
    data BLOB NOT NULL CHECK(length(data) <= 2097152),
    PRIMARY KEY(project_id, id),
    FOREIGN KEY(project_id, run_id) REFERENCES verification_runs(project_id, id)
) STRICT;

CREATE INDEX verification_artifacts_run ON verification_artifacts(project_id, run_id);
