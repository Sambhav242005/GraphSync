"""Read models and check aggregation for the execution API."""

from uuid import UUID

from app.contracts.domain import Task
from app.contracts.ports import CommandResult, VerificationResult
from app.db import Database
from app.scheduler import Scheduler, SchedulerError

from .dispatcher import Dispatcher
from .gating import MergeGate
from .runner import IsolatedTestRunner
from .transport import ExecutionDenied
from .types import (
    CheckExecution,
    CheckRequest,
    DispatchDecision,
    DispatchRequest,
    ExecutionStatus,
    ExecutionStatusView,
    MergeDecision,
    MergeDecisionRequest,
    PreviewDecision,
    PreviewRequest,
    PrepareMergeRequest,
    RepairDecision,
    RepairRequest,
)


class ExecutionService:
    def __init__(
        self, database: Database, scheduler: Scheduler, dispatcher: Dispatcher,
        runner: IsolatedTestRunner, gate: MergeGate,
    ) -> None:
        self._database = database
        self._scheduler = scheduler
        self._dispatcher = dispatcher
        self._runner = runner
        self._gate = gate

    @property
    def available_checks(self) -> tuple[str, ...]:
        return self._runner.checks

    def dispatch(self, project_id: UUID, request: DispatchRequest) -> DispatchDecision:
        return self._dispatcher.dispatch(project_id, request)

    def reconcile(self, project_id: UUID) -> tuple[Task, ...]:
        return self._dispatcher.reconcile(project_id)

    def cancel(self, project_id: UUID, task_id: UUID, expected_version: int) -> Task:
        return self._dispatcher.cancel(project_id, task_id, expected_version)

    def run_check(self, project_id: UUID, request: CheckRequest) -> CheckExecution:
        return self._runner.run(project_id, request)

    def preview(
        self, project_id: UUID, task_id: UUID, request: PreviewRequest,
    ) -> PreviewDecision:
        return self._gate.preview(
            project_id, task_id, request.snapshot_id, request.commit_sha, request.ref,
        )

    def prepare_merge(
        self, project_id: UUID, task_id: UUID, request: PrepareMergeRequest,
    ):
        return self._gate.prepare(
            project_id, task_id, request.source_snapshot_id, request.expected_target_sha,
            expected_version=request.expected_version,
        )

    def record_candidate_checks(
        self, project_id: UUID, task_id: UUID, candidate_id: UUID, expected_version: int,
        report: VerificationResult,
    ):
        return self._gate.record_checks(project_id, task_id, candidate_id, expected_version, report)

    def decide_merge(
        self, project_id: UUID, candidate_id: UUID, request: MergeDecisionRequest,
    ) -> MergeDecision:
        return self._gate.decide(project_id, candidate_id, request)

    def repair(self, project_id: UUID, task_id: UUID, request: RepairRequest) -> RepairDecision:
        return self._gate.repair(project_id, task_id, request.reason)

    def status(self, project_id: UUID, *, run_id: UUID | None = None) -> ExecutionStatusView:
        with self._database.read(project_id) as repos:
            tasks = [task for task in repos.tasks.list() if run_id is None or task.run_id == run_id]
            attempts = {task.id: [] for task in tasks}
            for attempt in repos.attempts.list():
                if attempt.task_id in attempts:
                    attempts[attempt.task_id].append(attempt)
            usage = {
                task.id: tuple(repos.usage.for_attempt(attempts[task.id][-1].id))
                for task in tasks if attempts[task.id]
            }
            verification: dict[UUID, tuple[int, bool | None]] = {}
            for event in repos.events.after(limit=1_000):
                if event.kind != "verification.completed":
                    continue
                task_id = event.payload.get("task_id")
                if not isinstance(task_id, str):
                    continue
                key = UUID(task_id)
                passed = event.payload.get("passed")
                verification[key] = (
                    verification.get(key, (0, None))[0] + 1,
                    passed if isinstance(passed, bool) else None,
                )
            snapshots = {snapshot.id: snapshot for snapshot in repos.snapshots.list()}
        rows = []
        for task in sorted(tasks, key=lambda item: str(item.id)):
            attempt = max(attempts[task.id], key=lambda item: (item.created_at, item.id), default=None)
            snapshot = snapshots.get(attempt.snapshot_id) if attempt else None
            count, passed = verification.get(task.id, (0, None))
            rows.append(ExecutionStatus(
                task_id=task.id, run_id=task.run_id, title=task.title, stage=task.stage,
                execution_state=task.execution_state, integration_state=task.integration_state,
                version=task.version, ref=task.target_ref,
                snapshot_id=snapshot.id if snapshot else None,
                commit_sha=snapshot.commit_sha if snapshot else None,
                attempt_id=attempt.id if attempt else None,
                attempt_state=attempt.state if attempt else None,
                session_id=attempt.session_id if attempt else None,
                provider=attempt.provider if attempt else None,
                usage=usage.get(task.id, ()), check_count=count, last_verification_passed=passed,
            ))
        return ExecutionStatusView(project_id=project_id, tasks=tuple(rows))

    def checks(self, project_id: UUID, task_id: UUID) -> tuple[CheckExecution, ...]:
        with self._database.read(project_id) as repos:
            if repos.tasks.get(task_id) is None:
                raise SchedulerError("task_not_found", "Task does not exist in this project")
            events = [
                event for event in repos.events.after(limit=1_000)
                if event.kind == "verification.completed" and event.payload.get("task_id") == str(task_id)
                and "artifact_id" in event.payload
            ]
        result = []
        for event in events:
            payload = event.payload
            artifact = payload.get("artifact_id")
            if not isinstance(artifact, str) or event.snapshot_id is None or event.ref is None:
                continue
            result.append(CheckExecution(
                task_id=task_id, check_id=str(payload["check_id"]),
                result=CommandResult(
                    state=payload["state"], exit_code=payload.get("exit_code"),
                    artifact_ids=(UUID(artifact),),
                ),
                snapshot_id=event.snapshot_id, ref=event.ref,
                commit_sha=str(payload["commit_sha"]), worktree_id=UUID(str(payload["worktree_id"])),
                output_sha256=str(payload["output_sha256"]), output_bytes=int(payload["output_bytes"]),
                truncated=bool(payload["truncated"]), output_preview=str(payload.get("output_preview", "")),
            ))
        return tuple(result)

    def record_checks(
        self, project_id: UUID, task_id: UUID, checks: tuple[CheckExecution, ...], *, expected_version: int,
    ) -> Task:
        if not checks:
            raise ExecutionDenied("missing_checks", "At least one configured check is required")
        if len({check.snapshot_id for check in checks}) != 1:
            raise ExecutionDenied("snapshot_mismatch", "All checks must cover one exact snapshot")
        report = VerificationResult(
            snapshot_id=checks[0].snapshot_id, checks=tuple(check.result for check in checks),
        )
        return self._scheduler.record_verification(
            project_id, task_id, report, expected_version=expected_version,
        )
