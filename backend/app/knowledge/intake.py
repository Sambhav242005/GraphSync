"""Atomically record original knowledge evidence and queue local extraction work."""

from datetime import datetime, timezone
from hashlib import sha256
from uuid import UUID, uuid4

from ..contracts.domain import Evidence
from ..db import Database
from ..db.repositories import UnitOfWork
from .types import MAX_CONTENT_BYTES, ContentFormat, IntakeResult, KnowledgeSubmission, NoteOriginal


def _content(submission: KnowledgeSubmission) -> tuple[bytes, ContentFormat]:
    raw = submission.content
    if not 0 < len(raw) <= MAX_CONTENT_BYTES:
        raise ValueError(f"Knowledge content must be 1 through {MAX_CONTENT_BYTES} bytes")
    if isinstance(raw, str):
        try:
            raw = raw.encode("utf-8")
        except UnicodeError:
            raise ValueError("Knowledge text must be valid UTF-8") from None
    if len(raw) > MAX_CONTENT_BYTES:
        raise ValueError(f"Knowledge content must be 1 through {MAX_CONTENT_BYTES} bytes")
    try:
        raw.decode("utf-8")
    except UnicodeError:
        if submission.kind != "log":
            raise ValueError("Notes and decision proposals must be valid UTF-8") from None
        return raw, "bytes"
    return raw, "utf-8"


def _task_scope(repos: UnitOfWork, submission: KnowledgeSubmission) -> UUID | None:
    if submission.attempt_id is not None:
        attempt = repos.attempts.get(submission.attempt_id)
        if attempt is None or attempt.snapshot_id != submission.snapshot_id or (
            submission.task_id is not None and submission.task_id != attempt.task_id
        ):
            raise ValueError("The attempt is outside the submitted task or snapshot scope")
        return attempt.task_id
    if submission.task_id is not None:
        task = repos.tasks.get(submission.task_id)
        if task is None or task.target_ref != submission.ref:
            raise ValueError("The task is outside the submitted branch scope")
    return submission.task_id


class KnowledgeIntake:
    """Accept authenticated provenance from a trusted, project-scoped caller."""

    def __init__(self, database: Database, project_id: UUID) -> None:
        self._db = database
        self._project_id = project_id

    def ingest(self, submission: KnowledgeSubmission, *, actor_id: UUID | None = None) -> IntakeResult:
        with self._db.transaction(self._project_id) as repos:
            return self.record(repos, submission, actor_id=actor_id)

    def record(self, repos: UnitOfWork, submission: KnowledgeSubmission, *, actor_id: UUID | None = None) -> IntakeResult:
        """Attach evidence to the caller's existing project transaction."""
        if repos.projects.get().id != self._project_id:
            raise ValueError("Knowledge transaction belongs to another project")
        content, encoding = _content(submission)
        content_hash = sha256(content).hexdigest()
        snapshot = repos.snapshots.get(submission.snapshot_id)
        if snapshot is None or snapshot.ref != submission.ref or snapshot.state == "unavailable":
            raise ValueError("The snapshot is unavailable in the submitted project and branch")
        task_id = _task_scope(repos, submission)
        original = NoteOriginal(
            id=uuid4(), project_id=self._project_id, snapshot_id=snapshot.id, evidence_id=uuid4(),
            kind=submission.kind, status="observed" if submission.kind == "log" else "proposed",
            content=content, content_format=encoding, content_hash=content_hash, actor_id=actor_id,
            task_id=task_id, attempt_id=submission.attempt_id, source_key=submission.source_key,
            created_at=datetime.now(timezone.utc),
        )
        existing = repos.notes.duplicate(original)
        if existing is not None:
            evidence = repos.evidence.get(existing.evidence_id)
            extraction = repos.notes.for_original(snapshot.id, existing.id)
            if evidence is None or extraction is None:
                raise RuntimeError("The original has incomplete evidence or extraction state")
            return IntakeResult(original=existing, evidence=evidence, extraction=extraction, created=False)

        evidence = Evidence(
            id=original.evidence_id, project_id=self._project_id, snapshot_id=snapshot.id,
            kind=original.kind, content_hash=content_hash, source_id=original.id,
        )
        repos.evidence.add(evidence)
        repos.notes.add(original)
        extraction = repos.notes.enqueue(original)
        event = repos.events.append(
            "note.created",
            {
                "note_id": str(original.id), "evidence_id": str(evidence.id),
                "kind": original.kind, "status": original.status, "extraction_job_id": str(extraction.id),
            },
            snapshot_id=snapshot.id, ref=snapshot.ref, actor_id=actor_id, timestamp=original.created_at,
        )
        return IntakeResult(
            original=original, evidence=evidence, extraction=extraction, created=True, event_seq=event.seq,
        )
