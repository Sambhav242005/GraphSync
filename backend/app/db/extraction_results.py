"""Scoped persistence for immutable extraction outcomes."""

import json
import sqlite3
from uuid import UUID

from app.knowledge.extraction_types import StoredExtraction


class ExtractionResults:
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        self._connection = connection
        self._scope = str(project_id)

    def add(self, record: StoredExtraction) -> None:
        if str(record.project_id) != self._scope:
            raise ValueError("The extraction result is outside the transaction project")
        if any(candidate.evidence_id != record.evidence_id for candidate in record.outcome.candidates):
            raise ValueError("The extraction candidates do not match the result evidence")
        self._connection.execute(
            """INSERT INTO knowledge_extraction_results (
                project_id, job_id, snapshot_id, note_id, evidence_id, schema_version, content_hash, outcome, created_at
            ) VALUES (
                :project_id, :job_id, :snapshot_id, :note_id, :evidence_id, :schema_version, :content_hash,
                :outcome, :created_at
            )""",
            {**record.model_dump(mode="json"), "outcome": record.outcome.model_dump_json()},
        )

    def get(self, snapshot_id: UUID, job_id: UUID) -> StoredExtraction | None:
        row = self._connection.execute(
            """SELECT * FROM knowledge_extraction_results
               WHERE project_id = ? AND snapshot_id = ? AND job_id = ?""",
            (self._scope, str(snapshot_id), str(job_id)),
        ).fetchone()
        return self._record(row) if row is not None else None

    def for_snapshot(self, snapshot_id: UUID, *, limit: int = 100) -> tuple[StoredExtraction, ...]:
        if type(limit) is not int or not 1 <= limit <= 1_000:
            raise ValueError("Extraction result limit must be 1 through 1000")
        rows = self._connection.execute(
            """SELECT * FROM knowledge_extraction_results
               WHERE project_id = ? AND snapshot_id = ? ORDER BY created_at, job_id LIMIT ?""",
            (self._scope, str(snapshot_id), limit),
        )
        return tuple(self._record(row) for row in rows)

    @staticmethod
    def _record(row: sqlite3.Row) -> StoredExtraction:
        return StoredExtraction.model_validate({**dict(row), "outcome": json.loads(row["outcome"])})
