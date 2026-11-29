CREATE TABLE worktrees (
    id TEXT NOT NULL,
    project_id TEXT NOT NULL REFERENCES projects(id),
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    ref TEXT NOT NULL,
    path TEXT NOT NULL UNIQUE,
    base_sha TEXT NOT NULL,
    adoption_approval_id TEXT,
    head_sha TEXT,
    overlay_hash TEXT,
    overlay_generation INTEGER NOT NULL CHECK (overlay_generation >= 0),
    state TEXT NOT NULL CHECK (state IN ('provisioning', 'active', 'unavailable')),
    version INTEGER NOT NULL CHECK (version > 0),
    PRIMARY KEY (project_id, id),
    UNIQUE (project_id, attempt_id),
    UNIQUE (project_id, ref),
    UNIQUE (project_id, id, attempt_id),
    FOREIGN KEY (project_id, run_id) REFERENCES runs(project_id, id),
    FOREIGN KEY (project_id, task_id) REFERENCES tasks(project_id, id),
    CHECK (state <> 'active' OR head_sha IS NOT NULL)
) STRICT;

CREATE TABLE reservations (
    fencing_token INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL,
    worktree_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    scope_ref TEXT NOT NULL,
    path TEXT NOT NULL,
    path_key TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    FOREIGN KEY (project_id, worktree_id, attempt_id) REFERENCES worktrees(project_id, id, attempt_id)
) STRICT;

CREATE INDEX live_reservations ON reservations(project_id, scope_ref, expires_at);
