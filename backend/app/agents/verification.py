"""Command-level evidence, separate from the authorization to merge or re-run."""

from base64 import b64encode
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from typing import Literal
from uuid import UUID, uuid4

from app.cognition.redaction import redact_excerpt
from app.contracts.domain import ContentHash, Contract, Snapshot
from app.db.verification import PreviewFrame, Step, VerificationRun
from app.knowledge.decisions import clean
from app.projects.service import ProjectError, ProjectService

from .local import Blocked


class VerificationHistory(Contract):
    scope: Snapshot
    revision: Snapshot
    runs: tuple[VerificationRun, ...]
    truncated: bool
    activity: str | None = None


class VerificationArtifact(Contract):
    scope: Snapshot
    revision: Snapshot
    run_id: UUID
    id: UUID
    kind: Literal["log", "png"]
    digest: ContentHash
    content: str


def safe_output(raw: str) -> tuple[str, bool]:
    stripped = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", raw)
    stripped = "".join(c for c in stripped if c in "\r\n\t" or c.isprintable())
    text, ranges = redact_excerpt(stripped)
    return text, bool(ranges) or stripped != raw


class Trace:
    """Collect evidence once, on the execution path. Only the sanitized bytes are persisted."""

    def __init__(self):
        self.steps: list[Step] = []
        self.files = {}
        self.remaining = 1024 * 1024
        self.inputs = None
        self.frames: list[PreviewFrame] = []
        self.baseline_sha = None
        self.baseline_frames: list[PreviewFrame] = []

    def add(self, label, kind, code, output="", *, duration_ms=None, image=None, output_sha256=None,
            truncated=False, redacted=False):
        visible, masked = safe_output(output)
        encoded = visible.encode()
        limit = min(self.remaining, 128 * 1024)
        artifact = None
        if encoded and limit:
            artifact = uuid4()
            safe = encoded[-limit:].decode(errors="ignore").encode()
            self.remaining -= len(safe)
            self.files[artifact] = ("log", safe)
        self.steps.append(Step(label=clean(label)[:300], kind=kind, exit_code=code, duration_ms=duration_ms,
                               image=clean(image)[:96] if image else None,
                               output_sha256=output_sha256 or sha256(output.encode()).hexdigest(),
                               artifact_id=artifact, redacted=redacted or masked,
                               truncated=truncated or len(encoded) > limit))

    def error(self, failure):
        if self.steps and self.steps[-1].exit_code != 0:
            return
        self.add(getattr(failure, "step", "Verification unavailable"), "discovery",
                 getattr(failure, "code", None), getattr(failure, "diagnostic", str(failure)),
                 output_sha256=getattr(failure, "log_hash", None))


class InvalidCheckpoint(Blocked):
    """The verified worker turn cannot be restored safely."""


def recovery_hash(data):
    return sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class VerificationService:
    def __init__(self, db):
        self.db = db
        self.projects = ProjectService(db)

    def record(self, project, snapshot_id, phase, inputs, trace, *, attempt_id=None, turn=None,
               reused_from=None, problem=None, recovery=None):
        with self.db.transaction(project) as repos:
            snapshot = repos.snapshots.get(snapshot_id)
            attempt = repos.attempts.get(attempt_id) if attempt_id else None
            if (not snapshot or snapshot.overlay_hash or (attempt_id and not attempt)
                    or (phase == "proposal" and (not attempt or attempt.snapshot_id != snapshot.id))):
                raise Blocked("The check no longer belongs to this snapshot.")
            task = repos.tasks.get(attempt.task_id) if attempt else None
            steps, frames = tuple(trace.steps), tuple(trace.frames)
            baseline_sha, baseline_frames = trace.baseline_sha, tuple(trace.baseline_frames)
            if reused_from:
                original = repos.verification.get(reused_from)
                if (not original or original.phase != "proposal" or original.state != "passed"
                        or original.attempt_id != attempt_id or original.inputs != inputs or steps or trace.files):
                    raise Blocked("No matching prior verification for these inputs.")
                steps, frames = original.steps, original.frames
                baseline_sha, baseline_frames = original.baseline_sha, original.baseline_frames
            checks = [step for step in steps if step.kind != "preview"]
            if any(step.exit_code not in (0, None) for step in checks):
                state = "failed"
            elif problem or any(step.exit_code is None for step in checks):
                state = "blocked"
            elif phase == "preview" and frames:
                state = "captured"
            elif any(step.kind == "test" for step in checks):
                state = "passed"
            else:
                state = "blocked"
            saved = repos.workers.load(attempt_id) if recovery is not None else None
            if saved and (phase != "proposal" or not saved.get("pending") or saved["turn"] + 1 != turn
                          or saved["manifest"] != recovery["manifest"]):
                raise InvalidCheckpoint("The saved turn changed before verification finished.")
            result = VerificationRun(
                id=uuid4(), project_id=project, snapshot_id=snapshot.id, commit_sha=snapshot.commit_sha,
                task_id=task.id if task else None, title=clean(task.title) if task else None, attempt_id=attempt_id,
                turn=turn, phase=phase, state=state, created_at=datetime.now(timezone.utc), inputs=inputs,
                reused_from=reused_from, steps=steps, problem=clean(problem)[:400] if problem else None,
                frames=frames, baseline_sha=baseline_sha, baseline_frames=baseline_frames,
                recovery_hash=recovery_hash(recovery) if saved else None,
            )
            repos.verification.add(result, trace.files)
            if saved:
                # A crash must never leave a completed run without its matching resumption data.
                repos.workers.save(attempt, {**saved, "verified": {"id": str(result.id), "data": recovery}})
            return result

    def _scope(self, project, request, candidate):
        scope = self.projects.board(project, request.snapshot_id, request.ref, request.commit_sha).scope
        if not candidate:
            return scope, scope
        with self.db.read(project) as repos:
            row = repos.merge_candidates.get(candidate)
            if row and row.candidate_snapshot_id:
                source = repos.snapshots.get(row.source_snapshot_id)
                revision = repos.snapshots.get(row.candidate_snapshot_id)
                if (revision and revision.ref == row.target_ref and revision.commit_sha == row.candidate_sha and
                        ((scope.ref, scope.commit_sha) == (source.ref, row.source_sha)
                         or (scope.ref, scope.commit_sha) == (row.target_ref, row.expected_target_sha))):
                    return scope, revision
        raise ProjectError("candidate_unavailable", "The merge candidate is unavailable for this revision.", status=404)

    def history(self, project, request, candidate=None):
        scope, revision = self._scope(project, request, candidate)
        with self.db.read(project) as repos:
            runs = repos.verification.recent(revision)
        return VerificationHistory(scope=scope, revision=revision, runs=runs[:50], truncated=len(runs) > 50)

    def artifact(self, project, request, run_id, artifact_id, candidate=None):
        scope, revision = self._scope(project, request, candidate)
        with self.db.read(project) as repos:
            run = repos.verification.get(run_id)
            pin = repos.snapshots.get(run.snapshot_id) if run else None
            if pin and not pin.overlay_hash and (pin.ref, pin.commit_sha) == (revision.ref, revision.commit_sha):
                result = repos.verification.artifact(run, artifact_id)
                if result:
                    kind, data, digest = result
                    content = b64encode(data).decode("ascii") if kind == "png" else data.decode()
                    return VerificationArtifact(scope=scope, revision=revision, id=artifact_id, run_id=run_id,
                                                kind=kind, digest=digest, content=content)
        raise ProjectError("artifact_unavailable", "This artifact is unavailable for the selected run.", status=404)
