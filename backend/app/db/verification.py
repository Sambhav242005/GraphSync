"""Append-only records for actual command results and safe operator artifacts."""

from hashlib import sha256
from typing import Literal
from uuid import UUID

from app.contracts.domain import CommitSha, ContentHash, Contract, Nonnegative, UtcTimestamp


class Step(Contract):
    label: str
    kind: Literal["build", "test", "setup", "preview", "discovery"]
    exit_code: int | None
    duration_ms: Nonnegative | None
    image: str | None
    output_sha256: ContentHash | None
    artifact_id: UUID | None
    redacted: bool = False
    truncated: bool = False


class PreviewFrame(Contract):
    id: UUID
    device: Literal["desktop", "tablet", "mobile"]
    width: Nonnegative
    height: Nonnegative
    page_errors: Nonnegative
    request_errors: Nonnegative


class VerificationRun(Contract):
    id: UUID
    project_id: UUID
    snapshot_id: UUID
    commit_sha: CommitSha
    task_id: UUID | None
    title: str | None
    attempt_id: UUID | None
    turn: Nonnegative | None
    phase: Literal["proposal", "branch", "candidate", "revision", "preview"]
    state: Literal["passed", "failed", "blocked", "captured"]
    created_at: UtcTimestamp
    inputs: ContentHash
    reused_from: UUID | None = None
    recovery_hash: ContentHash | None = None
    steps: tuple[Step, ...]
    problem: str | None = None
    frames: tuple[PreviewFrame, ...] = ()
    baseline_sha: CommitSha | None = None
    baseline_frames: tuple[PreviewFrame, ...] = ()


class VerificationRecords:
    def __init__(self, connection, project):
        self.db, self.project = connection, project

    def add(self, run, files):
        if run.project_id != self.project:
            raise ValueError("Verification belongs to another project")
        project = str(self.project)
        self.db.execute("""INSERT INTO verification_runs
            (project_id,id,snapshot_id,attempt_id,reused_from,record) VALUES(?,?,?,?,?,?)""", (
                project, str(run.id), str(run.snapshot_id), str(run.attempt_id) if run.attempt_id else None,
                str(run.reused_from) if run.reused_from else None, run.model_dump_json()))
        for key, (kind, data) in files.items():
            self.db.execute("""INSERT INTO verification_artifacts
                (project_id,id,run_id,kind,digest,data) VALUES(?,?,?,?,?,?)""",
                (project, str(key), str(run.id), kind, sha256(data).hexdigest(), data))

    def get(self, key):
        row = self.db.execute("SELECT record FROM verification_runs WHERE project_id=? AND id=?",
                              (str(self.project), str(key))).fetchone()
        return VerificationRun.model_validate_json(row[0]) if row else None

    def for_output(self, attempt_id, snapshot_id, phase):
        row = self.db.execute("""SELECT record FROM verification_runs
            WHERE project_id=? AND attempt_id=? AND snapshot_id=? AND json_extract(record,'$.phase')=?
            ORDER BY rowid DESC LIMIT 1""", (str(self.project), str(attempt_id), str(snapshot_id), phase)).fetchone()
        return VerificationRun.model_validate_json(row[0]) if row else None

    def recent(self, snapshot):
        # A published Git commit may also have a candidate snapshot with a different internal ID.
        rows = self.db.execute("""
            SELECT v.record FROM verification_runs v JOIN snapshots s
              ON s.project_id=v.project_id AND s.id=v.snapshot_id
            WHERE v.project_id=? AND s.ref=? AND s.commit_sha=? AND s.overlay_hash IS NULL
            ORDER BY v.rowid DESC LIMIT 51""",
            (str(self.project), snapshot.ref, snapshot.commit_sha))
        return tuple(VerificationRun.model_validate_json(row[0]) for row in rows)

    def artifact(self, run, artifact_id):
        kind = "png" if any(f.id == artifact_id for f in (*run.frames, *run.baseline_frames)) else "log"
        if kind == "log" and not any(step.artifact_id == artifact_id for step in run.steps):
            return None
        row = self.db.execute("""SELECT data, digest FROM verification_artifacts
            WHERE project_id=? AND run_id=? AND id=? AND kind=?""",
            (str(self.project), str(run.reused_from or run.id), str(artifact_id), kind)).fetchone()
        if not row or sha256(row[0]).hexdigest() != row[1]:
            return None
        return kind, row[0], row[1]
