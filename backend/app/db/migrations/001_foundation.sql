CREATE TABLE projects (
    id TEXT PRIMARY KEY NOT NULL,
    repo_root TEXT NOT NULL,
    integration_ref TEXT NOT NULL,
    goal TEXT NOT NULL,
    policy_version INTEGER NOT NULL CHECK (policy_version > 0)
) STRICT;

CREATE TABLE runs (
    project_id TEXT NOT NULL REFERENCES projects(id),
    id TEXT NOT NULL,
    state TEXT NOT NULL,
    budgets TEXT NOT NULL CHECK (json_valid(budgets)),
    created_at TEXT NOT NULL,
    finished_at TEXT,
    PRIMARY KEY (project_id, id)
) STRICT;

CREATE TABLE tasks (
    project_id TEXT NOT NULL REFERENCES projects(id),
    id TEXT NOT NULL,
    run_id TEXT,
    title TEXT NOT NULL,
    acceptance TEXT NOT NULL CHECK (json_valid(acceptance)),
    target_ref TEXT NOT NULL,
    planned_paths TEXT NOT NULL CHECK (json_valid(planned_paths)),
    owner_id TEXT,
    stage TEXT NOT NULL,
    execution_state TEXT NOT NULL,
    integration_state TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version > 0),
    blocker TEXT,
    PRIMARY KEY (project_id, id),
    FOREIGN KEY (project_id, run_id) REFERENCES runs(project_id, id)
) STRICT;

CREATE TABLE task_dependencies (
    project_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    dependency_id TEXT NOT NULL CHECK (task_id <> dependency_id),
    position INTEGER NOT NULL CHECK (position >= 0),
    PRIMARY KEY (project_id, task_id, dependency_id),
    UNIQUE (project_id, task_id, position),
    FOREIGN KEY (project_id, task_id) REFERENCES tasks(project_id, id),
    FOREIGN KEY (project_id, dependency_id) REFERENCES tasks(project_id, id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT;

CREATE TABLE refs (
    project_id TEXT NOT NULL REFERENCES projects(id),
    full_ref TEXT NOT NULL,
    observed_head_sha TEXT,
    state TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    PRIMARY KEY (project_id, full_ref)
) STRICT;

CREATE TABLE ref_observations (
    project_id TEXT NOT NULL,
    full_ref TEXT NOT NULL,
    observed_head_sha TEXT,
    state TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    PRIMARY KEY (project_id, full_ref, observed_at),
    FOREIGN KEY (project_id, full_ref) REFERENCES refs(project_id, full_ref)
) STRICT;

CREATE TABLE snapshots (
    project_id TEXT NOT NULL REFERENCES projects(id),
    id TEXT NOT NULL,
    ref TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    worktree_id TEXT,
    overlay_hash TEXT,
    overlay_generation INTEGER,
    graph_revision INTEGER NOT NULL CHECK (graph_revision >= 0),
    state TEXT NOT NULL,
    PRIMARY KEY (project_id, id),
    CHECK ((overlay_hash IS NULL) = (overlay_generation IS NULL)),
    CHECK (overlay_hash IS NULL OR (worktree_id IS NOT NULL AND overlay_generation > 0))
) STRICT;

CREATE INDEX snapshots_ref ON snapshots(project_id, ref, commit_sha);

CREATE TABLE attempts (
    project_id TEXT NOT NULL,
    id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    run_id TEXT,
    snapshot_id TEXT NOT NULL,
    agent_id TEXT,
    session_id TEXT,
    worktree_id TEXT,
    state TEXT NOT NULL,
    provider TEXT,
    model TEXT,
    context_manifest_id TEXT,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    PRIMARY KEY (project_id, id),
    UNIQUE (project_id, task_id, id, snapshot_id),
    FOREIGN KEY (project_id, task_id) REFERENCES tasks(project_id, id),
    FOREIGN KEY (project_id, run_id) REFERENCES runs(project_id, id),
    FOREIGN KEY (project_id, snapshot_id) REFERENCES snapshots(project_id, id)
) STRICT;

CREATE TABLE entities (
    project_id TEXT NOT NULL REFERENCES projects(id),
    id TEXT NOT NULL,
    kind TEXT NOT NULL,
    canonical_key TEXT NOT NULL,
    PRIMARY KEY (project_id, id),
    UNIQUE (project_id, kind, canonical_key)
) STRICT;

CREATE TABLE evidence (
    project_id TEXT NOT NULL,
    id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    span TEXT CHECK (span IS NULL OR json_valid(span)),
    source_id TEXT,
    PRIMARY KEY (project_id, id),
    FOREIGN KEY (project_id, snapshot_id) REFERENCES snapshots(project_id, id)
) STRICT;

CREATE INDEX evidence_snapshot ON evidence(project_id, snapshot_id, kind, content_hash);

CREATE TABLE graph_records (
    project_id TEXT NOT NULL,
    id TEXT NOT NULL,
    snapshot_id TEXT,
    approved_decision_id TEXT,
    layer TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    predicate TEXT NOT NULL,
    value TEXT CHECK (value IS NULL OR json_valid(value)),
    status TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    supersedes_id TEXT,
    PRIMARY KEY (project_id, id),
    FOREIGN KEY (project_id, snapshot_id) REFERENCES snapshots(project_id, id),
    FOREIGN KEY (project_id, subject_id) REFERENCES entities(project_id, id),
    FOREIGN KEY (project_id, supersedes_id) REFERENCES graph_records(project_id, id),
    CHECK (snapshot_id IS NOT NULL OR (layer = 'intentional' AND approved_decision_id IS NOT NULL))
) STRICT;

CREATE INDEX graph_scope ON graph_records(project_id, snapshot_id, subject_id, predicate);

CREATE TABLE graph_evidence (
    project_id TEXT NOT NULL,
    record_id TEXT NOT NULL,
    evidence_id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position >= 0),
    PRIMARY KEY (project_id, record_id, evidence_id),
    UNIQUE (project_id, record_id, position),
    FOREIGN KEY (project_id, record_id) REFERENCES graph_records(project_id, id),
    FOREIGN KEY (project_id, evidence_id) REFERENCES evidence(project_id, id)
) STRICT;

CREATE TABLE policies (
    project_id TEXT NOT NULL REFERENCES projects(id),
    version INTEGER NOT NULL CHECK (version > 0),
    rules TEXT NOT NULL CHECK (json_valid(rules)),
    limits TEXT NOT NULL CHECK (json_valid(limits)),
    approval_id TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (project_id, version)
) STRICT;

CREATE TABLE grants (
    project_id TEXT NOT NULL,
    id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    capability_ids TEXT NOT NULL CHECK (json_valid(capability_ids)),
    allowed_paths TEXT NOT NULL CHECK (json_valid(allowed_paths)),
    argument_constraints TEXT NOT NULL CHECK (json_valid(argument_constraints)),
    policy_version INTEGER NOT NULL,
    expires_at TEXT NOT NULL,
    state TEXT NOT NULL,
    PRIMARY KEY (project_id, id),
    FOREIGN KEY (project_id, task_id, attempt_id, snapshot_id)
        REFERENCES attempts(project_id, task_id, id, snapshot_id),
    FOREIGN KEY (project_id, policy_version) REFERENCES policies(project_id, version)
) STRICT;

CREATE TABLE usage (
    project_id TEXT NOT NULL REFERENCES projects(id),
    call_id TEXT NOT NULL,
    attempt_id TEXT,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    category TEXT NOT NULL,
    count_source TEXT NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cached_input_tokens INTEGER,
    duration_ms INTEGER NOT NULL CHECK (duration_ms >= 0),
    PRIMARY KEY (project_id, call_id),
    FOREIGN KEY (project_id, attempt_id) REFERENCES attempts(project_id, id)
) STRICT;

CREATE TABLE events (
    project_id TEXT NOT NULL REFERENCES projects(id),
    seq INTEGER NOT NULL CHECK (seq > 0),
    run_id TEXT,
    kind TEXT NOT NULL,
    ref TEXT,
    snapshot_id TEXT,
    graph_revision INTEGER,
    actor_id TEXT,
    payload TEXT NOT NULL CHECK (json_valid(payload)),
    timestamp TEXT NOT NULL,
    PRIMARY KEY (project_id, seq),
    FOREIGN KEY (project_id, run_id) REFERENCES runs(project_id, id),
    FOREIGN KEY (project_id, snapshot_id) REFERENCES snapshots(project_id, id)
) STRICT;
