CREATE TABLE local_proposals (
    project_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    evidence_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    preview_hash TEXT NOT NULL,
    replacement TEXT NOT NULL,
    test_path TEXT NOT NULL,
    PRIMARY KEY (project_id, attempt_id),
    FOREIGN KEY (project_id, task_id, attempt_id, snapshot_id)
        REFERENCES attempts(project_id, task_id, id, snapshot_id),
    FOREIGN KEY (project_id, evidence_id) REFERENCES evidence(project_id, id),
    FOREIGN KEY (project_id, source_id) REFERENCES evidence(project_id, id)
) STRICT;

CREATE TABLE local_outputs (
    project_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    PRIMARY KEY (project_id, attempt_id),
    FOREIGN KEY (project_id, attempt_id) REFERENCES local_proposals(project_id, attempt_id),
    FOREIGN KEY (project_id, snapshot_id) REFERENCES snapshots(project_id, id)
) STRICT;

CREATE TABLE local_candidates (
    project_id TEXT NOT NULL,
    candidate_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    task_version INTEGER NOT NULL CHECK (task_version > 0),
    UNIQUE (project_id, attempt_id, task_version),
    PRIMARY KEY (project_id, candidate_id),
    FOREIGN KEY (project_id, attempt_id) REFERENCES local_outputs(project_id, attempt_id),
    FOREIGN KEY (project_id, candidate_id) REFERENCES merge_candidates(project_id, id)
) STRICT;
