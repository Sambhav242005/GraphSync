CREATE TABLE knowledge_extraction_results (
    project_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    note_id TEXT NOT NULL,
    evidence_id TEXT NOT NULL,
    schema_version INTEGER NOT NULL CHECK (schema_version > 0),
    content_hash TEXT NOT NULL CHECK (length(content_hash) = 64 AND content_hash NOT GLOB '*[^a-f0-9]*'),
    outcome TEXT NOT NULL CHECK (json_valid(outcome)),
    created_at TEXT NOT NULL,
    PRIMARY KEY (project_id, job_id),
    FOREIGN KEY (project_id, job_id) REFERENCES knowledge_extraction_jobs(project_id, id),
    FOREIGN KEY (project_id, snapshot_id, note_id) REFERENCES knowledge_notes(project_id, snapshot_id, id),
    FOREIGN KEY (project_id, evidence_id) REFERENCES evidence(project_id, id)
) STRICT;

CREATE INDEX knowledge_extraction_result_scope ON knowledge_extraction_results (
    project_id, snapshot_id, created_at, job_id
);

CREATE TRIGGER knowledge_extraction_result_scope_matches
BEFORE INSERT ON knowledge_extraction_results
WHEN NOT EXISTS (
    SELECT 1 FROM knowledge_extraction_jobs AS job
    JOIN knowledge_notes AS note
      ON note.project_id = job.project_id AND note.snapshot_id = job.snapshot_id AND note.id = job.note_id
    WHERE job.project_id = NEW.project_id AND job.snapshot_id = NEW.snapshot_id AND job.id = NEW.job_id
        AND job.note_id = NEW.note_id AND job.schema_version = NEW.schema_version AND job.state = 'completed'
        AND note.evidence_id = NEW.evidence_id AND note.content_hash = NEW.content_hash
)
BEGIN
    SELECT RAISE(ABORT, 'Extraction result does not match its completed job and original evidence');
END;
