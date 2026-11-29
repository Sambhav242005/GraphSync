CREATE TABLE skill_sources (
    project_id TEXT NOT NULL REFERENCES projects(id),
    id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('github', 'folder')),
    location TEXT NOT NULL,
    branch TEXT NOT NULL,
    subfolder TEXT NOT NULL,
    revision TEXT NOT NULL,
    manifest TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version > 0),
    PRIMARY KEY(project_id, id),
    UNIQUE(project_id, kind, location, branch, subfolder)
) STRICT;
