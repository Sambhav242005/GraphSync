ALTER TABLE tasks ADD COLUMN harness TEXT NOT NULL DEFAULT 'ollama'
    CHECK (harness IN ('ollama', 'codex', 'opencode'));

CREATE TABLE run_branch_inputs (
    project_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    ref TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    PRIMARY KEY (project_id, run_id, ref),
    FOREIGN KEY (project_id, run_id) REFERENCES runs(project_id, id),
    FOREIGN KEY (project_id, snapshot_id) REFERENCES snapshots(project_id, id)
) STRICT;
