-- Only the latest parsed input on each branch is needed to reuse unchanged Git blobs.
CREATE TABLE structural_cache (
    project_id TEXT NOT NULL,
    ref TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    observations TEXT NOT NULL CHECK(json_valid(observations)),
    PRIMARY KEY(project_id, ref),
    FOREIGN KEY(project_id, snapshot_id) REFERENCES snapshots(project_id, id)
) STRICT;

CREATE TABLE semantic_inputs (
    project_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    record_id TEXT NOT NULL,
    path TEXT NOT NULL,
    dependency TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    PRIMARY KEY(project_id, snapshot_id, record_id, dependency),
    FOREIGN KEY(project_id, snapshot_id) REFERENCES snapshots(project_id, id),
    FOREIGN KEY(project_id, record_id) REFERENCES graph_records(project_id, id)
) STRICT;
CREATE INDEX semantic_dependents ON semantic_inputs(project_id, snapshot_id, dependency);
CREATE INDEX graph_layers ON graph_records(project_id, snapshot_id, layer, predicate);
CREATE INDEX graph_branch_history ON events(project_id, ref, kind, seq);
CREATE INDEX cited_observations ON graph_evidence(project_id, evidence_id, record_id);
