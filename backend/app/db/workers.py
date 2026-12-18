"""Project-local, single-use queue tickets and bounded recovery checkpoints."""

import json
from time import time
from uuid import UUID, uuid4

from app.contracts.domain import Contract


class Ticket(Contract):
    task_id: UUID
    ticket: UUID
    expires: int
    reason: str | None


class Workers:
    def __init__(self, connection, project):
        self.db = connection
        self.project = str(project)

    def has_work(self):
        return bool(self.db.execute(
            """SELECT EXISTS(SELECT 1 FROM worker_queue WHERE project_id=? AND reason IS NULL AND expires>?)
               OR EXISTS(SELECT 1 FROM worker_checkpoints WHERE project_id=?
                         AND json_extract(payload,'$.review_hash') IS NULL)""",
            (self.project, int(time()), self.project)).fetchone()[0])

    def queue(self):
        return [Ticket.model_validate(dict(row)) for row in self.db.execute(
            "SELECT task_id, ticket, expires, reason FROM worker_queue WHERE project_id=? ORDER BY rowid",
            (self.project,))]

    def enqueue(self, task_id):
        self.db.execute("INSERT INTO worker_queue VALUES (?,?,?,?,NULL)",
                        (self.project, str(task_id), str(uuid4()), int(time()) + 86400))

    def discard(self, task_id):
        self.db.execute("DELETE FROM worker_queue WHERE project_id=? AND task_id=?",
                        (self.project, str(task_id)))

    def block(self, entry, reason):
        self.db.execute("UPDATE worker_queue SET reason=? WHERE project_id=? AND task_id=? AND ticket=?",
                        (reason, self.project, str(entry.task_id), str(entry.ticket)))

    def approved(self, task_id, ticket):
        return self.db.execute(
            """SELECT 1 FROM worker_queue WHERE project_id=? AND task_id=? AND ticket=?
               AND expires>? AND reason IS NULL""", (self.project, str(task_id), str(ticket), int(time()))
        ).fetchone() is not None

    def occupied(self):
        return self.db.execute(
            "SELECT count(*) FROM attempts WHERE provider='codex-repository' AND state IN ('queued','running')"
        ).fetchone()[0]

    def pending_input(self, ref, exclude_task):
        return bool(self.db.execute(
            """SELECT 1 FROM attempts a JOIN snapshots s
               ON a.project_id=s.project_id AND s.id=a.snapshot_id
               WHERE a.project_id=? AND s.ref=? AND a.task_id<>?
               AND a.provider='codex-repository' AND a.state IN ('queued','running','paused') LIMIT 1""",
            (self.project, ref, str(exclude_task))).fetchone())

    def save(self, attempt, payload):
        self.db.execute(
            """INSERT INTO worker_checkpoints VALUES (?,?,?,?,?)
               ON CONFLICT(project_id,attempt_id) DO UPDATE SET payload=excluded.payload""",
            (self.project, str(attempt.task_id), str(attempt.id), str(attempt.snapshot_id),
             json.dumps(payload, ensure_ascii=False, separators=(",", ":"))))

    def load(self, attempt_id, *, review=False):
        row = self.db.execute("SELECT payload FROM worker_checkpoints WHERE project_id=? AND attempt_id=?",
                              (self.project, str(attempt_id))).fetchone()
        value = json.loads(row[0]) if row else None
        # A checked proposal retains no live worker authority or runnable job.
        return value if value and ("review_hash" in value) == review else None

    def clear(self, attempt_id):
        self.db.execute("DELETE FROM worker_checkpoints WHERE project_id=? AND attempt_id=?",
                        (self.project, str(attempt_id)))
