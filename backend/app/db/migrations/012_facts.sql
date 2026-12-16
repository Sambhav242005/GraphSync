-- Additive four-layer fact store. Safe to re-apply: every object is IF NOT EXISTS.
-- All rows are project scoped; scope columns identify exactly one ref/commit/overlay.

CREATE TABLE IF NOT EXISTS graph_facts (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL,
    project_id TEXT NOT NULL REFERENCES projects(id),
    ref TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    overlay TEXT NOT NULL DEFAULT '',
    generation INTEGER NOT NULL DEFAULT 0,
    layer TEXT NOT NULL CHECK(layer IN ('intentional','structural','semantic','operational')),
    subject_id TEXT NOT NULL,
    predicate TEXT NOT NULL,
    value_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('observed','inferred','reviewed','disputed','superseded')),
    source_path TEXT,
    start_line INTEGER,
    end_line INTEGER,
    source_hash TEXT,
    model_tag TEXT,
    model_digest TEXT,
    version INTEGER NOT NULL CHECK(version > 0),
    supersedes_id TEXT,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    dependencies_json TEXT NOT NULL DEFAULT '[]',
    tombstone INTEGER NOT NULL DEFAULT 0 CHECK(tombstone IN (0,1)),
    created_at TEXT NOT NULL,
    UNIQUE(project_id, id, version)
) STRICT;

CREATE INDEX IF NOT EXISTS graph_facts_scope
    ON graph_facts(project_id, ref, commit_sha, overlay, generation, layer);
CREATE INDEX IF NOT EXISTS graph_facts_subject
    ON graph_facts(project_id, ref, subject_id, predicate);

CREATE TABLE IF NOT EXISTS semantic_units (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL,
    project_id TEXT NOT NULL REFERENCES projects(id),
    ref TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    overlay TEXT NOT NULL DEFAULT '',
    generation INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL CHECK(kind IN ('system','feature','code')),
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    flow_json TEXT NOT NULL DEFAULT '[]',
    evidence_json TEXT NOT NULL DEFAULT '[]',
    dependencies_json TEXT NOT NULL DEFAULT '[]',
    model_tag TEXT,
    model_digest TEXT,
    status TEXT NOT NULL CHECK(status IN ('observed','inferred','reviewed','disputed','superseded','stale')),
    version INTEGER NOT NULL CHECK(version > 0),
    supersedes_id TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(project_id, id, version)
) STRICT;

CREATE INDEX IF NOT EXISTS semantic_units_scope
    ON semantic_units(project_id, ref, commit_sha, overlay, generation, kind);

CREATE TABLE IF NOT EXISTS fact_dependencies (
    project_id TEXT NOT NULL REFERENCES projects(id),
    fact_id TEXT NOT NULL,
    dependency_id TEXT NOT NULL,
    PRIMARY KEY(project_id, fact_id, dependency_id)
) STRICT;

CREATE INDEX IF NOT EXISTS fact_dependencies_reverse
    ON fact_dependencies(project_id, dependency_id);

CREATE TABLE IF NOT EXISTS fact_watches (
    project_id TEXT NOT NULL REFERENCES projects(id),
    ref TEXT NOT NULL,
    head TEXT NOT NULL,
    overlay TEXT NOT NULL DEFAULT '',
    generation INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(project_id, ref)
) STRICT;

CREATE TABLE IF NOT EXISTS fact_extraction_calls (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id TEXT NOT NULL UNIQUE,
    project_id TEXT NOT NULL REFERENCES projects(id),
    item_id TEXT NOT NULL,
    ref TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    overlay TEXT NOT NULL DEFAULT '',
    generation INTEGER NOT NULL DEFAULT 0,
    model_tag TEXT NOT NULL,
    model_digest TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS fact_reviews (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects(id),
    fact_id TEXT NOT NULL,
    expected_version INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('reviewed','disputed')),
    description TEXT,
    created_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS fact_jobs (
    id TEXT NOT NULL PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    ref TEXT NOT NULL,
    expected_head TEXT NOT NULL,
    overlay TEXT NOT NULL DEFAULT '',
    expected_generation INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL CHECK(state IN ('running','applied','rejected')),
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
) STRICT;
