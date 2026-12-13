"""Versioned evidence manifests. Store reference IDs, never prompts or provider credentials."""

from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from app.contracts.domain import ContentHash, Contract, Nonnegative, RepoPath, UtcTimestamp


def now():
    return datetime.now(timezone.utc)


class Receipt(Contract):
    id: UUID
    task_id: UUID
    attempt_id: UUID
    snapshot_id: UUID
    grant_id: UUID
    previous_id: UUID | None
    revision: ContentHash
    intent_revision: ContentHash
    graph_revision: Nonnegative
    turn: Nonnegative
    status: Literal["pending", "accepted", "returned", "invalidated"] = "pending"
    items: tuple[str, ...]
    evidence: tuple[UUID, ...]
    paths: tuple[RepoPath, ...]
    changes: Nonnegative
    removed: Nonnegative
    created_at: UtcTimestamp
    accepted_at: UtcTimestamp | None = None
    returned_at: UtcTimestamp | None = None
    invalidated_at: UtcTimestamp | None = None
    provider_turn: ContentHash | None = None
    model: str | None = None
    provider_tokens: Nonnegative | None = None


class WorkerContexts:
    def __init__(self, connection, project):
        self.db = connection
        self.project = str(project)

    def get(self, manifest):
        row = self.db.execute("SELECT record FROM worker_contexts WHERE project_id=? AND id=?",
                              (self.project, str(manifest))).fetchone()
        return Receipt.model_validate_json(row[0]) if row else None

    def recent(self, snapshot):
        return tuple(Receipt.model_validate_json(row[0]) for row in self.db.execute(
            "SELECT record FROM worker_contexts WHERE project_id=? AND snapshot_id=? ORDER BY rowid DESC LIMIT 100",
            (self.project, str(snapshot))))

    def for_attempt(self, attempt):
        return tuple(Receipt.model_validate_json(row[0]) for row in self.db.execute(
            "SELECT record FROM worker_contexts WHERE project_id=? AND attempt_id=? ORDER BY rowid DESC LIMIT 32",
            (self.project, str(attempt))))

    def last_accepted(self, attempt):
        for row in self.db.execute("""
            SELECT record FROM worker_contexts WHERE project_id=? AND attempt_id=? AND status<>'pending'
            ORDER BY rowid DESC""", (self.project, str(attempt))):
            item = Receipt.model_validate_json(row[0])
            if item.accepted_at:
                return item
        return None

    def add(self, item: Receipt):
        if item.status != "pending" or item.accepted_at or item.returned_at:
            raise ValueError("Only a pending worker context may be issued")
        if item.previous_id:
            prior = self.get(item.previous_id)
            if not prior or prior.attempt_id != item.attempt_id or not prior.accepted_at:
                raise ValueError("Context updates must follow the same attempt")
        self.db.execute("INSERT INTO worker_contexts VALUES (?,?,?,?,?,?,?,?,?)", (
            self.project, str(item.id), str(item.task_id), str(item.attempt_id), str(item.snapshot_id),
            str(item.previous_id) if item.previous_id else None, item.status, item.revision, item.model_dump_json()))

    def _save(self, item, **changes):
        current = Receipt.model_validate({**item.model_dump(), **changes})
        row = self.db.execute("""
            UPDATE worker_contexts SET record=?, status=? WHERE project_id=? AND id=? AND revision=? AND status=?""",
            (current.model_dump_json(), current.status, self.project, str(item.id), item.revision, item.status))
        if row.rowcount != 1:
            raise ValueError("Context version changed")
        return current

    def accept(self, item, turn_hash, model):
        if item.accepted_at:
            if item.provider_turn != turn_hash:
                raise ValueError("Context belongs to a different Codex turn")
            return False
        self._save(item, status="invalidated" if item.invalidated_at else "accepted",
                   accepted_at=now(), provider_turn=turn_hash, model=model)
        return True

    def returned(self, item, turn_hash, tokens):
        if not item.accepted_at or item.provider_turn != turn_hash:
            raise ValueError("No accepted context for this Codex turn")
        if item.returned_at:
            return False
        self._save(item, status="invalidated" if item.invalidated_at else "returned",
                   returned_at=now(), provider_tokens=tokens)
        return True

    def invalidate(self, snapshot, task):
        scope = str(snapshot) if snapshot else None
        target = str(task) if task else None
        rows = self.db.execute("""
            SELECT c.record FROM worker_contexts c JOIN attempts a
            ON a.project_id=c.project_id AND a.context_manifest_id=c.id AND a.id=c.attempt_id
            WHERE c.project_id=? AND (? IS NULL OR c.snapshot_id=?) AND (? IS NULL OR c.task_id=?)
            AND a.state IN ('running','paused') AND c.status<>'invalidated'""", (
                self.project, scope, scope, target, target
            )).fetchall()
        return tuple(self._save(Receipt.model_validate_json(row[0]), status="invalidated", invalidated_at=now())
                     for row in rows)
