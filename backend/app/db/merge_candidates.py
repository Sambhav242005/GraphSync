"""Project-scoped candidate records and optimistic transitions."""

import sqlite3
from typing import Literal
from uuid import UUID

from app.contracts.domain import BranchRef, CommitSha, Contract, Positive
from app.contracts.ports import VerificationResult

CandidateState = Literal["checking", "blocked", "verified", "approved", "publishing", "published", "stale"]


class MergeCandidate(Contract):
    id: UUID
    project_id: UUID
    source_snapshot_id: UUID
    source_sha: CommitSha
    target_ref: BranchRef
    expected_target_sha: CommitSha
    candidate_sha: CommitSha | None = None
    candidate_snapshot_id: UUID | None = None
    checks: VerificationResult | None = None
    approval_id: UUID | None = None
    reason: str | None = None
    state: CandidateState
    version: Positive = 1


class MergeCandidates:
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        self._connection = connection
        self._project = project_id

    @staticmethod
    def _encode(candidate: MergeCandidate) -> dict:
        return {
            **candidate.model_dump(mode="json"),
            "checks": candidate.checks.model_dump_json() if candidate.checks is not None else None,
        }

    def add(self, candidate: MergeCandidate) -> None:
        if candidate.project_id != self._project:
            raise ValueError("Merge candidate is outside project scope")
        self._connection.execute(
            """INSERT INTO merge_candidates (id, project_id, source_snapshot_id, source_sha, target_ref,
                expected_target_sha, candidate_sha, candidate_snapshot_id, checks, approval_id, reason, state, version)
               VALUES (:id, :project_id, :source_snapshot_id, :source_sha, :target_ref, :expected_target_sha,
                :candidate_sha, :candidate_snapshot_id, :checks, :approval_id, :reason, :state, :version)""",
            self._encode(candidate),
        )

    def update(self, candidate: MergeCandidate, expected_version: int) -> None:
        if candidate.project_id != self._project or candidate.version != expected_version + 1:
            raise ValueError("Merge candidate is outside project scope or version order")
        cursor = self._connection.execute(
            """UPDATE merge_candidates SET checks=:checks, approval_id=:approval_id, reason=:reason,
               state=:state, version=:version WHERE project_id=:project_id AND id=:id AND version=:expected""",
            {**self._encode(candidate), "expected": expected_version},
        )
        if cursor.rowcount != 1:
            raise ValueError("Merge candidate version is stale")

    def get(self, candidate_id: UUID) -> MergeCandidate | None:
        row = self._connection.execute(
            "SELECT * FROM merge_candidates WHERE project_id = ? AND id = ?", (str(self._project), str(candidate_id)),
        ).fetchone()
        return self._decode(row) if row else None

    def recent(self, ref: str) -> tuple[MergeCandidate, ...]:
        rows = self._connection.execute("""
            SELECT m.* FROM merge_candidates m JOIN snapshots s
              ON s.project_id=m.project_id AND s.id=m.source_snapshot_id
            WHERE m.project_id=? AND (m.target_ref=? OR s.ref=?) ORDER BY m.rowid DESC LIMIT 101""",
            (str(self._project), ref, ref))
        return tuple(self._decode(row) for row in rows)

    def listing(self, state: CandidateState | None = None) -> tuple[MergeCandidate, ...]:
        rows = self._connection.execute(
            "SELECT * FROM merge_candidates WHERE project_id = ? AND (? IS NULL OR state = ?) ORDER BY id",
            (str(self._project), state, state),
        )
        return tuple(self._decode(row) for row in rows)

    @staticmethod
    def _decode(row: sqlite3.Row) -> MergeCandidate:
        fields = dict(row)
        if fields["checks"] is not None:
            fields["checks"] = VerificationResult.model_validate_json(fields["checks"])
        return MergeCandidate.model_validate(fields)
