CREATE TABLE worker_contexts (
    project_id TEXT NOT NULL,
    id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    previous_id TEXT,
    status TEXT NOT NULL CHECK(status IN ('pending','accepted','returned','invalidated')),
    revision TEXT NOT NULL,
    record TEXT NOT NULL CHECK(json_valid(record)),
    PRIMARY KEY(project_id, id),
    FOREIGN KEY(project_id, task_id, attempt_id, snapshot_id)
        REFERENCES attempts(project_id, task_id, id, snapshot_id),
    FOREIGN KEY(project_id, previous_id) REFERENCES worker_contexts(project_id, id)
) STRICT;
CREATE INDEX context_attempt ON worker_contexts(project_id, attempt_id);
CREATE INDEX context_revision ON worker_contexts(project_id, snapshot_id);
