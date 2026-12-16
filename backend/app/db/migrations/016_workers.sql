CREATE TABLE worker_queue (
    project_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    ticket TEXT NOT NULL UNIQUE,
    expires INTEGER NOT NULL,
    reason TEXT,
    PRIMARY KEY (project_id, task_id),
    FOREIGN KEY (project_id, task_id) REFERENCES tasks(project_id, id)
) STRICT;

CREATE TABLE worker_checkpoints (
    project_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    payload TEXT NOT NULL CHECK (json_valid(payload) AND length(payload) <= 900000),
    PRIMARY KEY (project_id, attempt_id),
    FOREIGN KEY (project_id, task_id, attempt_id, snapshot_id)
        REFERENCES attempts(project_id, task_id, id, snapshot_id)
) STRICT;
