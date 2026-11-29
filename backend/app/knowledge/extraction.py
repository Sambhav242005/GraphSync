"""Process durable extraction leases without holding storage locks during inference."""

from datetime import datetime, timezone
from hashlib import sha256
from uuid import UUID

from ..cognition.extraction import EvidenceExtractor, ExtractionOutcome, validate_predicates
from ..contracts.ports import ExtractionRequest, ModelLimits
from ..db import Database
from ..db.repositories import UnitOfWork
from .extraction_types import ExtractionRun, StoredExtraction
from .types import EXTRACTION_SCHEMA_VERSION, ExtractionJob

LOCAL_LIMITS = ModelLimits(max_input_bytes=16_384, max_output_tokens=512, max_requests=0)


class ExtractionWorker:
    """Consume scoped notes. Validated results remain candidates for the graph."""

    def __init__(self, database: Database, project_id: UUID, extractor: EvidenceExtractor | None = None) -> None:
        self._db = database
        self._project = project_id
        self._extractor = extractor if extractor is not None else EvidenceExtractor()

    def run_next(
        self, snapshot_id: UUID, *, allowed_predicates: tuple[str, ...], limits: ModelLimits = LOCAL_LIMITS,
    ) -> ExtractionRun | None:
        validate_predicates(allowed_predicates)
        with self._db.transaction(self._project) as repos:
            snapshot = repos.snapshots.get(snapshot_id)
            if snapshot is None or snapshot.state == "unavailable":
                raise ValueError("The extraction snapshot is unavailable in the project")
            job = repos.notes.claim(snapshot_id, now=datetime.now(timezone.utc))
            if job is None:
                return None
            if job.schema_version != EXTRACTION_SCHEMA_VERSION:
                return self._fail(repos, job, "unsupported_schema")
            original = repos.notes.get(snapshot.id, job.note_id)
            evidence = repos.evidence.get(original.evidence_id) if original else None
            if original is None or evidence is None or (
                evidence.snapshot_id != snapshot.id or evidence.kind != original.kind
                or evidence.source_id != original.id or evidence.content_hash != original.content_hash
                or sha256(original.content).hexdigest() != original.content_hash
            ):
                return self._fail(repos, job, "invalid_evidence")

        try:
            text = original.text()
            if text is None:
                outcome = ExtractionOutcome(mode="abstained", reason_code="binary_original")
            else:
                request = ExtractionRequest(
                    snapshot=snapshot, evidence=evidence, excerpt=text, allowed_predicates=allowed_predicates,
                    limits=limits.model_copy(update={"max_requests": 0}) if job.attempts > limits.max_requests else limits,
                )
                outcome = self._extractor.review(request)
        except ValueError:
            with self._db.transaction(self._project) as repos:
                return self._fail(repos, job, "invalid_evidence")

        with self._db.transaction(self._project) as repos:
            current = repos.snapshots.get(snapshot.id)
            if current is None or current.state == "unavailable":
                return self._fail(repos, job, "snapshot_unavailable")
            if (
                current.ref, current.commit_sha, current.worktree_id, current.overlay_hash, current.overlay_generation
            ) != (
                snapshot.ref, snapshot.commit_sha, snapshot.worktree_id, snapshot.overlay_hash, snapshot.overlay_generation
            ):
                return self._fail(repos, job, "snapshot_changed")
            now = datetime.now(timezone.utc)
            finished = repos.notes.finish(job, now=now, succeeded=True)
            result = StoredExtraction(
                job_id=job.id, project_id=self._project, snapshot_id=snapshot.id, note_id=original.id,
                evidence_id=evidence.id, schema_version=job.schema_version, content_hash=original.content_hash,
                outcome=outcome, created_at=now,
            )
            repos.extractions.add(result)
            return ExtractionRun(job=finished, result=result)

    @staticmethod
    def _fail(repos: UnitOfWork, job: ExtractionJob, reason: str) -> ExtractionRun:
        now = datetime.now(timezone.utc)
        finished = repos.notes.finish(job, now=now, succeeded=False)
        repos.events.append(
            "knowledge.extraction.failed",
            {"job_id": str(job.id), "reason": reason},
            snapshot_id=job.snapshot_id, timestamp=now,
        )
        return ExtractionRun(job=finished)
