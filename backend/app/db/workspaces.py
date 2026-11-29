"""Persistent worktree ownership and fencing for the trusted workspace service."""

from datetime import datetime, timezone
import sqlite3
from typing import Literal
from uuid import UUID

from app.contracts.domain import BranchRef, CommitSha, ContentHash, Contract, Nonnegative, Positive, RepoPath, UtcTimestamp


class Worktree(Contract):
    id: UUID
    project_id: UUID
    run_id: UUID
    task_id: UUID
    attempt_id: UUID
    ref: BranchRef
    path: str
    base_sha: CommitSha
    adoption_approval_id: UUID | None = None
    head_sha: CommitSha | None = None
    overlay_hash: ContentHash | None = None
    overlay_generation: Nonnegative = 0
    state: Literal["provisioning", "active", "unavailable"] = "provisioning"
    version: Positive = 1


class Reservation(Contract):
    fencing_token: Positive
    project_id: UUID
    worktree_id: UUID
    attempt_id: UUID
    scope_ref: BranchRef
    path: RepoPath
    expires_at: UtcTimestamp


def _time(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


class Workspaces:
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        self.connection = connection
        self.project_id = project_id
        self.scope = str(project_id)

    def add(self, record: Worktree) -> None:
        if record.project_id != self.project_id:
            raise ValueError("Worktree is outside the transaction scope")
        self.connection.execute(
            """INSERT INTO worktrees (id, project_id, run_id, task_id, attempt_id, ref, path,
               base_sha, adoption_approval_id, head_sha, overlay_hash, overlay_generation, state, version)
               VALUES (:id, :project_id, :run_id, :task_id, :attempt_id, :ref, :path,
               :base_sha, :adoption_approval_id, :head_sha, :overlay_hash, :overlay_generation, :state, :version)""",
            record.model_dump(mode="json"),
        )

    def get(self, worktree_id: UUID) -> Worktree | None:
        row = self.connection.execute(
            "SELECT * FROM worktrees WHERE project_id = ? AND id = ?", (self.scope, str(worktree_id)),
        ).fetchone()
        return Worktree.model_validate(dict(row)) if row else None

    def list(self) -> tuple[Worktree, ...]:
        return tuple(Worktree.model_validate(dict(row)) for row in self.connection.execute(
            "SELECT * FROM worktrees WHERE project_id = ? ORDER BY ref", (self.scope,),
        ))

    def observe(self, record: Worktree, expected_version: int) -> None:
        if record.project_id != self.project_id or record.version != expected_version + 1:
            raise ValueError("Worktree observation is outside scope or version order")
        result = self.connection.execute(
            """UPDATE worktrees SET head_sha=:head_sha, overlay_hash=:overlay_hash,
               overlay_generation=:overlay_generation, state=:state, version=:version
               WHERE project_id=:project_id AND id=:id AND version=:expected""",
            {**record.model_dump(mode="json"), "expected": expected_version},
        )
        if result.rowcount != 1:
            raise ValueError("Worktree observation is stale")

    def reserve(self, worktree: Worktree, path: str, now: datetime, expires_at: datetime) -> Reservation:
        if worktree.project_id != self.project_id or worktree.state != "active":
            raise ValueError("An active worktree in this project is required")
        key = path.casefold()
        rows = self.connection.execute(
            """SELECT path_key FROM reservations WHERE project_id=? AND scope_ref=? AND expires_at>?""",
            (self.scope, worktree.ref, _time(now)),
        )
        if any(key == other or key.startswith(other + "/") or other.startswith(key + "/") for (other,) in rows):
            raise ValueError("The requested path overlaps a live reservation")
        cursor = self.connection.execute(
            """INSERT INTO reservations(project_id, worktree_id, attempt_id, scope_ref, path, path_key, expires_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (self.scope, str(worktree.id), str(worktree.attempt_id), worktree.ref, path, key, _time(expires_at)),
        )
        return Reservation(fencing_token=cursor.lastrowid, project_id=self.project_id, worktree_id=worktree.id,
                           attempt_id=worktree.attempt_id, scope_ref=worktree.ref, path=path, expires_at=expires_at)

    def release(self, reservation: Reservation) -> bool:
        if reservation.project_id != self.project_id:
            return False
        result = self.connection.execute(
            "DELETE FROM reservations WHERE project_id=? AND worktree_id=? AND attempt_id=? AND fencing_token=?",
            (self.scope, str(reservation.worktree_id), str(reservation.attempt_id), reservation.fencing_token),
        )
        return result.rowcount == 1
