CREATE TABLE knowledge_watches (
    project_id TEXT NOT NULL REFERENCES projects(id),
    ref TEXT NOT NULL,
    head TEXT NOT NULL,
    worktree_id TEXT NOT NULL DEFAULT '',
    overlay TEXT NOT NULL DEFAULT '',
    generation INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (project_id, ref)
);

CREATE TABLE knowledge_maps (
    project_id TEXT NOT NULL REFERENCES projects(id),
    ref TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    overlay TEXT NOT NULL DEFAULT '',
    generation INTEGER NOT NULL DEFAULT 0,
    view_json TEXT NOT NULL,
    PRIMARY KEY (project_id, ref, commit_sha, overlay, generation)
);

CREATE TABLE knowledge_reviews (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL,
    ref TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    overlay TEXT NOT NULL,
    generation INTEGER NOT NULL,
    item_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    item_json TEXT NOT NULL,
    UNIQUE(project_id, ref, commit_sha, overlay, generation, item_id, version),
    FOREIGN KEY(project_id, ref, commit_sha, overlay, generation)
        REFERENCES knowledge_maps(project_id, ref, commit_sha, overlay, generation)
);

CREATE TABLE knowledge_packet_cache (
    project_id TEXT NOT NULL REFERENCES projects(id),
    ref TEXT NOT NULL,
    cache_key TEXT NOT NULL,
    packet_json TEXT NOT NULL,
    PRIMARY KEY(project_id, ref, cache_key)
);

