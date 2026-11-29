CREATE TABLE project_identities (
    project_id TEXT PRIMARY KEY NOT NULL REFERENCES projects(id),
    repo_key TEXT NOT NULL UNIQUE
) STRICT;

CREATE TABLE project_plans (
    project_id TEXT NOT NULL REFERENCES projects(id),
    id TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('draft', 'approved')),
    version INTEGER NOT NULL CHECK (version > 0),
    draft TEXT NOT NULL CHECK (json_valid(draft)),
    created_at TEXT NOT NULL,
    approved_at TEXT,
    PRIMARY KEY (project_id, id),
    CHECK ((state = 'approved') = (approved_at IS NOT NULL))
) STRICT;

CREATE TABLE project_run_starts (
    project_id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    plan_version INTEGER NOT NULL CHECK (plan_version > 0),
    run_id TEXT NOT NULL,
    integration_snapshot_id TEXT NOT NULL,
    PRIMARY KEY (project_id, idempotency_key),
    UNIQUE (project_id, plan_id),
    UNIQUE (project_id, run_id),
    FOREIGN KEY (project_id, plan_id) REFERENCES project_plans(project_id, id),
    FOREIGN KEY (project_id, run_id) REFERENCES runs(project_id, id),
    FOREIGN KEY (project_id, integration_snapshot_id) REFERENCES snapshots(project_id, id)
) STRICT;
