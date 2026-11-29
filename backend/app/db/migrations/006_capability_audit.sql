CREATE TABLE capability_tokens (
    project_id TEXT NOT NULL,
    grant_id TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE CHECK (length(token_hash) = 64),
    role TEXT NOT NULL,
    provider TEXT NOT NULL,
    PRIMARY KEY (project_id, grant_id),
    FOREIGN KEY (project_id, grant_id) REFERENCES grants(project_id, id)
) STRICT;

CREATE TABLE tool_audit (
    project_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    grant_id TEXT NOT NULL,
    capability_id TEXT,
    decision TEXT NOT NULL CHECK (decision IN ('allowed', 'denied')),
    outcome TEXT NOT NULL CHECK (outcome IN ('completed', 'failed', 'none')),
    reason_code TEXT NOT NULL,
    argument_count INTEGER NOT NULL CHECK (argument_count >= 0),
    timestamp TEXT NOT NULL,
    PRIMARY KEY (project_id, attempt_id, request_id),
    FOREIGN KEY (project_id, attempt_id) REFERENCES attempts(project_id, id),
    FOREIGN KEY (project_id, grant_id) REFERENCES capability_tokens(project_id, grant_id)
) STRICT;
