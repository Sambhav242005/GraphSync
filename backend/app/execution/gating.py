"""Repair and merge gating.

Git merge objects and conditional ref publication are owned by the existing
``MergeQueue``. This module only enforces when a candidate may enter that queue:
verified branch-local checks, exact target SHA, and distinct integration state.
It issues no Git command and performs no destructive operation.
"""

from datetime import datetime, timezone
from typing import Protocol
from uuid import UUID

from app.contracts.domain import ExecutionState, IntegrationState, Task
from app.contracts.ports import VerificationResult
from app.db import Database
from app.db.merge_candidates import MergeCandidate
from app.scheduler import Scheduler, SchedulerError
from app.workspace.merge import MergeApproval

from .transport import ExecutionDenied
from .types import MergeDecision, MergeDecisionRequest, PreviewDecision, RepairDecision

INTEGRATABLE = {IntegrationState.PROPOSED, IntegrationState.CHECKING, IntegrationState.VERIFIED}


def _now():
    return datetime.now(timezone.utc)


class MergePort(Protocol):
    def prepare(self, source_snapshot_id: UUID, expected_target_sha: str) -> MergeCandidate: ...

    def record_checks(
        self, candidate_id: UUID, expected_version: int, report: VerificationResult,
    ) -> MergeCandidate: ...

    def approve(self, approval: MergeApproval, expected_version: int) -> MergeCandidate: ...

    def publish(self, candidate_id: UUID, expected_version: int) -> MergeCandidate: ...


class MergeGate:
    def __init__(self, database: Database, scheduler: Scheduler, merge: MergePort, *, clock=_now) -> None:
        self._database = database
        self._scheduler = scheduler
        self._merge = merge
        self._clock = clock

    def target_head(self, project_id: UUID) -> str | None:
        with self._database.read(project_id) as repos:
            project = repos.projects.get()
            if project is None:
                return None
            ref = repos.refs.get(project.integration_ref)
        if ref is None or ref.state != "active":
            return None
        return ref.observed_head_sha

    def verification_passed(self, project_id: UUID, snapshot_id: UUID) -> bool | None:
        """Read the last recorded verification for an exact snapshot, if any."""
        with self._database.read(project_id) as repos:
            events = [
                event for event in repos.events.after(limit=1_000)
                if event.kind == "verification.completed" and event.snapshot_id == snapshot_id
            ]
        if not events:
            return None
        payload = events[-1].payload
        if isinstance(payload.get("passed"), bool):
            return payload["passed"]
        checks = payload.get("checks")
        if isinstance(checks, list):
            return all(
                isinstance(check, dict) and check.get("state") == "exited" and check.get("exit_code") == 0
                for check in checks
            )
        return None

    def preview(
        self, project_id: UUID, task_id: UUID, snapshot_id: UUID, commit_sha: str, ref: str,
    ) -> PreviewDecision:
        with self._database.read(project_id) as repos:
            task = repos.tasks.get(task_id)
            snapshot = repos.snapshots.get(snapshot_id)
            if task is None or snapshot is None:
                raise SchedulerError("task_not_found", "Task or snapshot does not exist in this project")
            if (snapshot.commit_sha, snapshot.ref) != (commit_sha, ref):
                raise ExecutionDenied("snapshot_changed", "Preview is bound to an exact revision")
            owned = snapshot.worktree_id is not None and any(
                attempt.snapshot_id == snapshot.id for attempt in repos.attempts.for_task(task_id)
            )
            if not owned and snapshot.ref != task.target_ref:
                raise ExecutionDenied("scope_mismatch", "Snapshot is not bound to this task")
        verified = self.verification_passed(project_id, snapshot_id) is True
        completed = task.execution_state == ExecutionState.COMPLETED and task.stage.value in {"optimize", "done"}
        expected = self.target_head(project_id)
        blockers = []
        if not completed:
            blockers.append("branch_work_unverified")
        if not verified:
            blockers.append("checks_not_passed")
        if task.integration_state not in INTEGRATABLE:
            blockers.append(f"integration_{task.integration_state.value}")
        if expected is None:
            blockers.append("target_unavailable")
        elif snapshot.commit_sha == expected:
            blockers.append("source_equals_target")
        return PreviewDecision(
            task_id=task.id, snapshot_id=snapshot.id, ref=snapshot.ref, commit_sha=snapshot.commit_sha,
            expected_target_sha=expected, branch_local_completed=completed,
            execution_state=task.execution_state, integration_state=task.integration_state,
            verified=verified, can_integrate=not blockers,
            reason=None if not blockers else ", ".join(blockers),
        )

    def prepare(
        self, project_id: UUID, task_id: UUID, source_snapshot_id: UUID, expected_target_sha: str,
        *, expected_version: int,
    ) -> MergeCandidate:
        with self._database.read(project_id) as repos:
            task = repos.tasks.get(task_id)
            snapshot = repos.snapshots.get(source_snapshot_id)
            if task is None or snapshot is None:
                raise SchedulerError("task_not_found", "Task or snapshot does not exist in this project")
            if not any(item.snapshot_id == source_snapshot_id for item in repos.attempts.for_task(task_id)):
                raise ExecutionDenied("scope_mismatch", "Source snapshot is not attached to this task")
        if self.verification_passed(project_id, source_snapshot_id) is not True:
            raise ExecutionDenied("checks_not_passed", "Only verified branch-local work can be integrated")
        if task.execution_state != ExecutionState.COMPLETED or task.integration_state != IntegrationState.PENDING:
            raise SchedulerError("invalid_transition", "Task is not ready for an integration proposal")
        if self.target_head(project_id) != expected_target_sha:
            raise ExecutionDenied("stale_target_sha", "The expected integration target SHA is stale")
        task = self._scheduler.record_integration(
            project_id, task_id, IntegrationState.PROPOSED, source_snapshot_id,
            expected_version=expected_version,
        )
        self._scheduler.record_integration(
            project_id, task_id, IntegrationState.CHECKING, source_snapshot_id,
            expected_version=task.version,
        )
        try:
            candidate = self._merge.prepare(source_snapshot_id, expected_target_sha)
        except Exception as error:
            current = self._task(project_id, task_id)
            self._scheduler.record_integration(
                project_id, task_id, IntegrationState.BLOCKED, source_snapshot_id,
                expected_version=current.version, reason=f"prepare_failed:{type(error).__name__}",
            )
            raise
        return candidate

    def record_checks(
        self, project_id: UUID, task_id: UUID, candidate_id: UUID, expected_version: int,
        report: VerificationResult,
    ) -> MergeCandidate:
        task = self._task(project_id, task_id)
        if task.integration_state != IntegrationState.CHECKING:
            raise SchedulerError("invalid_transition", "Candidate is not awaiting checks")
        candidate = self._merge.record_checks(candidate_id, expected_version, report)
        current = self._task(project_id, task_id)
        if candidate.state == "verified":
            self._scheduler.record_integration(
                project_id, task_id, IntegrationState.VERIFIED, candidate_id,
                expected_version=current.version,
            )
        elif candidate.state in {"blocked", "stale"}:
            self._scheduler.record_integration(
                project_id, task_id, IntegrationState.BLOCKED, candidate_id,
                expected_version=current.version, reason=candidate.reason or "candidate_checks_failed",
            )
        return candidate

    def decide(
        self, project_id: UUID, candidate_id: UUID, request: MergeDecisionRequest,
    ) -> MergeDecision:
        with self._database.read(project_id) as repos:
            candidate = repos.merge_candidates.get(candidate_id)
        if candidate is None or candidate.version != request.expected_version:
            raise ExecutionDenied("candidate_stale", "Merge candidate version changed")
        if candidate.expected_target_sha != request.expected_target_sha:
            raise ExecutionDenied("stale_target_sha", "Approval target does not match the candidate")
        current_head = self.target_head(project_id)
        if current_head != candidate.expected_target_sha:
            raise ExecutionDenied("stale_target_sha", "The integration target moved")
        approval = MergeApproval(
            id=request.approval.id, candidate_id=candidate_id, source_sha=request.approval.source_sha,
            expected_target_sha=request.expected_target_sha, candidate_sha=request.approval.candidate_sha,
        )
        if request.action == "approve" and candidate.state == "verified":
            updated = self._merge.approve(approval, request.expected_version)
            return MergeDecision(
                candidate_id=updated.id, state=updated.state, expected_target_sha=updated.expected_target_sha,
                current_target_sha=current_head, verified=True, integrated=False,
            )
        if request.action == "publish" and candidate.state == "approved":
            if self.target_head(project_id) != candidate.expected_target_sha:
                raise ExecutionDenied("stale_target_sha", "The integration target moved before publication")
            updated = self._merge.publish(candidate_id, request.expected_version)
            integrated = updated.state in {"published", "publishing"}
            if integrated:
                task_id = self._task_id_for_candidate(project_id, candidate_id)
                task = self._task(project_id, task_id)
                if task.integration_state == IntegrationState.VERIFIED:
                    self._scheduler.record_integration(
                        project_id, task_id, IntegrationState.MERGED, candidate_id,
                        expected_version=task.version,
                    )
            return MergeDecision(
                candidate_id=updated.id, state=updated.state, expected_target_sha=updated.expected_target_sha,
                current_target_sha=self.target_head(project_id), verified=True, integrated=integrated,
                reason=updated.reason,
            )
        raise ExecutionDenied("invalid_merge_transition", f"Cannot {request.action} a {candidate.state} candidate")

    def repair(self, project_id: UUID, task_id: UUID, reason: str) -> RepairDecision:
        with self._database.read(project_id) as repos:
            task = repos.tasks.get(task_id)
            attempts = repos.attempts.for_task(task_id)
            if task is None:
                raise SchedulerError("task_not_found", "Task does not exist in this project")
            if task.execution_state != ExecutionState.FAILED:
                raise SchedulerError("invalid_transition", "Only failed checks create a repair attempt")
            previous = attempts[-1] if attempts else None
        updated = self._scheduler.retry(project_id, task_id, expected_version=task.version)
        return RepairDecision(
            task_id=task.id, attempt_id=previous.id if previous else None,
            attempt_number=len(attempts) + 1, state=updated.execution_state,
            stage=updated.stage, reason=reason,
        )

    def _task(self, project_id: UUID, task_id: UUID) -> Task:
        with self._database.read(project_id) as repos:
            task = repos.tasks.get(task_id)
        if task is None:
            raise SchedulerError("task_not_found", "Task does not exist in this project")
        return task

    def _task_id_for_candidate(self, project_id: UUID, candidate_id: UUID) -> UUID:
        with self._database.read(project_id) as repos:
            candidate = repos.merge_candidates.get(candidate_id)
            snapshot = repos.snapshots.get(candidate.source_snapshot_id) if candidate else None
            if snapshot is None or snapshot.worktree_id is None:
                raise ExecutionDenied("scope_mismatch", "Candidate has no bound worktree")
            worktree = repos.workspaces.get(snapshot.worktree_id)
        if worktree is None:
            raise ExecutionDenied("scope_mismatch", "Candidate worktree is unknown")
        return worktree.task_id
