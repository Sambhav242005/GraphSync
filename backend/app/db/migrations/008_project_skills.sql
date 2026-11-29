CREATE TABLE project_skill_selections (
    project_id TEXT NOT NULL,
    ref TEXT NOT NULL,
    path TEXT NOT NULL,
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    version INTEGER NOT NULL CHECK (version > 0),
    content_hash TEXT NOT NULL CHECK (length(content_hash) = 64 AND content_hash NOT GLOB '*[^a-f0-9]*'),
    actor TEXT NOT NULL CHECK (actor IN ('owner', 'operator')),
    decided_at TEXT NOT NULL,
    PRIMARY KEY (project_id, ref, path),
    FOREIGN KEY (project_id) REFERENCES projects(id)
) STRICT;

CREATE INDEX project_skill_selections_scope ON project_skill_selections (project_id, ref, path);
