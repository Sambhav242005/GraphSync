"""Project- and snapshot-scoped persistence for originals and extraction jobs."""

from datetime import datetime, timedelta, timezone
import sqlite3
from uuid import UUID, uuid4

from app.knowledge.types import (
    EXTRACTION_SCHEMA_VERSION, MAX_EXTRACTION_ATTEMPTS, ExtractionJob, NoteOriginal,
)


def _time(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Extraction lease timestamps must include a timezone")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


class KnowledgeNotes:
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        self._connection = connection
        self._scope = str(project_id)

    def get(self, snapshot_id: UUID, note_id: UUID) -> NoteOriginal | None:
        row = self._connection.execute(
            "SELECT * FROM knowledge_notes WHERE project_id = ? AND snapshot_id = ? AND id = ?",
            (self._scope, str(snapshot_id), str(note_id)),
        ).fetchone()
        return NoteOriginal.model_validate(dict(row)) if row is not None else None

    def duplicate(self, original: NoteOriginal) -> NoteOriginal | None:
        fields = original.model_dump(mode="json")
        if fields["project_id"] != self._scope:
            raise ValueError("The original is outside the transaction project")
        row = self._connection.execute(
            """SELECT * FROM knowledge_notes
               WHERE project_id = :project_id AND snapshot_id = :snapshot_id AND kind = :kind
                 AND content_hash = :content_hash AND actor_id IS :actor_id AND task_id IS :task_id
                 AND attempt_id IS :attempt_id AND source_key IS :source_key""",
            fields,
        ).fetchone()
        return NoteOriginal.model_validate(dict(row)) if row is not None else None

    def add(self, original: NoteOriginal) -> None:
        fields = original.model_dump(mode="json")
        if fields["project_id"] != self._scope:
            raise ValueError("The original is outside the transaction project")
        self._connection.execute(
            """INSERT INTO knowledge_notes (
                project_id, id, snapshot_id, evidence_id, kind, status, content, content_format,
                content_hash, actor_id, task_id, attempt_id, source_key, created_at
            ) VALUES (
                :project_id, :id, :snapshot_id, :evidence_id, :kind, :status, :content, :content_format,
                :content_hash, :actor_id, :task_id, :attempt_id, :source_key, :created_at
            )""",
            {**fields, "content": original.content},
        )

    def for_original(self, snapshot_id: UUID, note_id: UUID) -> ExtractionJob | None:
        row = self._connection.execute(
            """SELECT * FROM knowledge_extraction_jobs
               WHERE project_id = ? AND snapshot_id = ? AND note_id = ? AND schema_version = ?""",
            (self._scope, str(snapshot_id), str(note_id), EXTRACTION_SCHEMA_VERSION),
        ).fetchone()
        return ExtractionJob.model_validate(dict(row)) if row is not None else None

    def enqueue(self, original: NoteOriginal) -> ExtractionJob:
        if str(original.project_id) != self._scope:
            raise ValueError("The original is outside the transaction project")
        job = ExtractionJob(
            id=uuid4(), project_id=original.project_id, snapshot_id=original.snapshot_id,
            note_id=original.id, schema_version=EXTRACTION_SCHEMA_VERSION,
            created_at=original.created_at, updated_at=original.created_at,
        )
        self._connection.execute(
            """INSERT INTO knowledge_extraction_jobs (
                project_id, id, snapshot_id, note_id, schema_version, state, attempts,
                lease_id, lease_expires_at, created_at, updated_at
            ) VALUES (
                :project_id, :id, :snapshot_id, :note_id, :schema_version, :state, :attempts,
                :lease_id, :lease_expires_at, :created_at, :updated_at
            )""",
            {**job.model_dump(mode="json"), "created_at": _time(job.created_at), "updated_at": _time(job.updated_at)},
        )
        return job

    def claim(self, snapshot_id: UUID, *, now: datetime, lease_seconds: int = 60) -> ExtractionJob | None:
        if type(lease_seconds) is not int or not 1 <= lease_seconds <= 3_600:
            raise ValueError("Extraction lease must be 1 through 3600 seconds")
        fields = {
            "project": self._scope, "snapshot": str(snapshot_id), "now": _time(now),
            "expires": _time(now + timedelta(seconds=lease_seconds)), "lease": str(uuid4()),
            "max_attempts": MAX_EXTRACTION_ATTEMPTS,
        }
        self._connection.execute(
            """UPDATE knowledge_extraction_jobs
               SET state = 'failed', lease_id = NULL, lease_expires_at = NULL, updated_at = :now
               WHERE project_id = :project AND snapshot_id = :snapshot AND state = 'running'
                 AND lease_expires_at <= :now AND attempts >= :max_attempts""",
            fields,
        )
        row = self._connection.execute(
            """UPDATE knowledge_extraction_jobs
               SET state = 'running', attempts = attempts + 1, updated_at = :now,
                   lease_id = :lease, lease_expires_at = :expires
               WHERE project_id = :project AND snapshot_id = :snapshot AND id = (
                   SELECT id FROM knowledge_extraction_jobs
                   WHERE project_id = :project AND snapshot_id = :snapshot AND attempts < :max_attempts
                     AND (state = 'pending' OR (state = 'running' AND lease_expires_at <= :now))
                   ORDER BY created_at, id LIMIT 1
               )
               RETURNING *""",
            fields,
        ).fetchone()
        return ExtractionJob.model_validate(dict(row)) if row is not None else None

    def finish(self, claimed: ExtractionJob, *, now: datetime, succeeded: bool) -> ExtractionJob:
        if str(claimed.project_id) != self._scope or claimed.lease_id is None:
            raise ValueError("The extraction claim is outside the transaction scope")
        row = self._connection.execute(
            """UPDATE knowledge_extraction_jobs
               SET state = ?, updated_at = ?, lease_id = NULL, lease_expires_at = NULL
               WHERE project_id = ? AND snapshot_id = ? AND id = ?
                 AND state = 'running' AND lease_id = ? AND lease_expires_at > ?
               RETURNING *""",
            (
                "completed" if succeeded else "failed", _time(now), self._scope, str(claimed.snapshot_id),
                str(claimed.id), str(claimed.lease_id), _time(now),
            ),
        ).fetchone()
        if row is None:
            raise ValueError("The extraction lease is stale or expired")
        return ExtractionJob.model_validate(dict(row))
