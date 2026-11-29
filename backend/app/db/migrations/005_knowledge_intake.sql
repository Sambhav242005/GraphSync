CREATE TABLE knowledge_notes (
    project_id TEXT NOT NULL,
    id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    evidence_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('note', 'log', 'decision')),
    status TEXT NOT NULL CHECK (
        (kind = 'log' AND status = 'observed') OR (kind IN ('note', 'decision') AND status = 'proposed')
    ),
    content BLOB NOT NULL CHECK (length(content) BETWEEN 1 AND 65536),
    content_format TEXT NOT NULL CHECK (content_format = 'utf-8' OR (kind = 'log' AND content_format = 'bytes')),
    content_hash TEXT NOT NULL CHECK (length(content_hash) = 64 AND content_hash NOT GLOB '*[^a-f0-9]*'),
    actor_id TEXT,
    task_id TEXT,
    attempt_id TEXT,
    source_key TEXT CHECK (source_key IS NULL OR length(source_key) BETWEEN 1 AND 128),
    created_at TEXT NOT NULL,
    PRIMARY KEY (project_id, id),
    UNIQUE (project_id, snapshot_id, id),
    UNIQUE (project_id, evidence_id),
    FOREIGN KEY (project_id, snapshot_id) REFERENCES snapshots(project_id, id),
    FOREIGN KEY (project_id, evidence_id) REFERENCES evidence(project_id, id),
    FOREIGN KEY (project_id, task_id) REFERENCES tasks(project_id, id),
    FOREIGN KEY (project_id, task_id, attempt_id, snapshot_id)
        REFERENCES attempts(project_id, task_id, id, snapshot_id),
    CHECK (attempt_id IS NULL OR task_id IS NOT NULL)
) STRICT;

CREATE UNIQUE INDEX knowledge_note_identity ON knowledge_notes (
    project_id, snapshot_id, kind, content_hash, COALESCE(actor_id, ''), COALESCE(task_id, ''),
    COALESCE(attempt_id, ''), COALESCE(source_key, '')
);

CREATE TRIGGER knowledge_note_evidence_matches
BEFORE INSERT ON knowledge_notes
WHEN NOT EXISTS (
    SELECT 1 FROM evidence WHERE project_id = NEW.project_id AND id = NEW.evidence_id
        AND snapshot_id = NEW.snapshot_id AND source_id = NEW.id
        AND kind = NEW.kind AND content_hash = NEW.content_hash
)
BEGIN
    SELECT RAISE(ABORT, 'Knowledge evidence does not match the original scope');
END;

CREATE TRIGGER knowledge_note_no_update
BEFORE UPDATE ON knowledge_notes
BEGIN
    SELECT RAISE(ABORT, 'Knowledge originals are append-only');
END;

CREATE TRIGGER knowledge_note_no_delete
BEFORE DELETE ON knowledge_notes
BEGIN
    SELECT RAISE(ABORT, 'Knowledge originals are append-only');
END;

CREATE TRIGGER knowledge_proposal_not_approval
BEFORE INSERT ON graph_records
WHEN NEW.snapshot_id IS NULL AND EXISTS (
    SELECT 1 FROM knowledge_notes WHERE project_id = NEW.project_id
        AND id = NEW.approved_decision_id AND status = 'proposed'
)
BEGIN
    SELECT RAISE(ABORT, 'A proposed original cannot authorize project-wide intent');
END;

CREATE TABLE knowledge_extraction_jobs (
    project_id TEXT NOT NULL,
    id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    note_id TEXT NOT NULL,
    schema_version INTEGER NOT NULL CHECK (schema_version > 0),
    state TEXT NOT NULL CHECK (state IN ('pending', 'running', 'completed', 'failed')),
    attempts INTEGER NOT NULL CHECK (attempts BETWEEN 0 AND 3),
    lease_id TEXT,
    lease_expires_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (project_id, id),
    UNIQUE (project_id, snapshot_id, note_id, schema_version),
    FOREIGN KEY (project_id, snapshot_id, note_id) REFERENCES knowledge_notes(project_id, snapshot_id, id),
    CHECK ((state = 'running') = (lease_id IS NOT NULL)),
    CHECK ((state = 'running') = (lease_expires_at IS NOT NULL))
) STRICT;

CREATE INDEX knowledge_extraction_scope ON knowledge_extraction_jobs (
    project_id, snapshot_id, state, created_at, id
);
