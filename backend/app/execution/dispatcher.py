"""Dispatch ready tasks with an exact branch snapshot and minimum grants.

The scheduler owns claims and transitions; the workspace service owns Git worktrees.
This module only binds them to one attempt and reconciles observed worker state.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from typing import Literal, Protocol
from uuid import UUID, uuid4, uuid5

from app.capabilities.read_source import READ_SOURCE
from app.contracts.domain import ExecutionState, Project, Snapshot, Task
from app.contracts.ports import (
    Assignment,
    AttemptIdentity,
    CapabilityManifest,
    ContextManifest,
    Grant,
    ModelLimits,
    Selection,
    SessionEvent,
    SessionRef,
    TaskContext,
)
from app.db import Attempt, Database, WriteConflict
from app.scheduler import Scheduler, SchedulerError

from .adapter import WorkerAdapter
from .transport import ExecutionDenied, WorktreeResolver
from .types import DispatchDecision, DispatchRequest, ProviderCapabilities
from .types import CapabilityId, RepoPath

TERMINAL = {ExecutionState.COMPLETED, ExecutionState.FAILED, ExecutionState.CANCELED}
ObservedState = Literal["running", "completed", "failed", "unknown"]


def _now() -> datetime:
    return datetime.now(timezone.utc)


class WorkspaceProvisioner(Protocol):
    def provision(
        self, *, run_id: UUID, task_id: UUID, attempt_id: UUID, base_sha: str, adoption=None,
    ) -> Snapshot: ...

    def reconcile(self) -> dict[UUID, Snapshot | None]: ...


class CapabilityIssuer(Protocol):
    @property
    def catalog(self) -> tuple: ...

    def issue(
        self, selection: Selection, context: TaskContext, *, provider: str = "local", ttl_seconds: int = 300,
    ): ...


class SessionObserver(Protocol):
    def observe(self, session: SessionRef) -> ObservedState: ...


@dataclass(frozen=True)
class AdapterObserver:
    """Translate recorded adapter events; unobserved state stays unknown."""

    adapter: WorkerAdapter

    def observe(self, session: SessionRef) -> ObservedState:
        try:
            events = tuple(self.adapter.events(session))
        except ExecutionDenied:
            return "unknown"
        kind = events[-1].kind if events else "unknown"
        return {
            "started": "running", "completed": "completed", "failed": "failed",
            "canceled": "unknown", "unknown": "unknown", "output": "running", "usage": "running",
        }[kind]


class Dispatcher:
    def __init__(
        self, database: Database, scheduler: Scheduler, workspace: WorkspaceProvisioner,
        capabilities: CapabilityIssuer, adapter: WorkerAdapter, worktree_path: WorktreeResolver, *,
        observer: SessionObserver | None = None, provider: str = "codex", clock=_now,
    ) -> None:
        self._database = database
        self._scheduler = scheduler
        self._workspace = workspace
        self._capabilities = capabilities
        self._adapter = adapter
        self._worktree_path = worktree_path
        self._observer = observer or AdapterObserver(adapter)
        self._provider = provider
        self._clock = clock

    @staticmethod
    def committed_snapshot_id(project_id: UUID, ref: str, commit_sha: str) -> UUID:
        return uuid5(project_id, f"{ref}\0{commit_sha}")

    def dispatch(self, project_id: UUID, request: DispatchRequest) -> DispatchDecision:
        with self._database.read(project_id) as repos:
            task = repos.tasks.get(request.task_id)
            if task is None:
                raise SchedulerError("task_not_found", "Task does not exist in this project")
            if task.target_ref != request.ref:
                raise SchedulerError("scope_mismatch", "Task is outside the selected branch snapshot")
            if task.version != request.expected_version:
                raise WriteConflict("Task version changed")
            if not request.allowed_paths or not set(request.allowed_paths) <= set(task.planned_paths):
                raise ExecutionDenied("scope_expansion", "Granted paths must be a nonempty task subset")
            title = task.title
            run_id = task.run_id
            if run_id is None:
                raise SchedulerError("inactive_run", "A run is required before dispatch")

        base_id = self.committed_snapshot_id(project_id, request.ref, request.base_sha)
        with self._database.transaction(project_id) as repos:
            base = repos.snapshots.get(base_id)
            if base is None:
                base = Snapshot(
                    id=base_id, project_id=project_id, ref=request.ref,
                    commit_sha=request.base_sha, state="ready",
                )
                repos.snapshots.add(base)
            elif base.state == "unavailable" or base.commit_sha != request.base_sha:
                raise ExecutionDenied("snapshot_unavailable", "Base branch snapshot is unavailable")

        # The worktree service allocates by attempt id, so provision with a locally
        # generated id and bind the resulting exact snapshot to the claimed attempt.
        provision_id = uuid4()
        snapshot = self._workspace.provision(
            run_id=run_id, task_id=request.task_id, attempt_id=provision_id, base_sha=request.base_sha,
        )
        if (snapshot.commit_sha != request.base_sha or snapshot.worktree_id is None
                or snapshot.state == "unavailable" or snapshot.overlay_hash is not None):
            raise ExecutionDenied("snapshot_mismatch", "Worktree does not match the exact base snapshot")
        task, attempt = self._scheduler.reserve_attempt(
            project_id, task_id=request.task_id, snapshot_id=snapshot.id,
            expected_version=request.expected_version,
        )
        try:
            identity = AttemptIdentity(
                project_id=project_id, task_id=task.id, attempt_id=attempt.id, snapshot_id=snapshot.id,
            )
            context = TaskContext(
                identity=identity, role=request.role, summary=title, allowed_paths=request.allowed_paths,
            )
            selection = self._minimum_capabilities(request.allowed_paths)
            issued = self._capabilities.issue(selection, context, provider="local", ttl_seconds=300)
            manifest = CapabilityManifest(
                grant=issued.grant,
                content_hash=sha256(issued.grant.model_dump_json().encode("utf-8")).hexdigest(),
            )
            assignment = Assignment(
                task=context, snapshot=snapshot, worktree_id=snapshot.worktree_id,
                limits=ModelLimits(max_input_bytes=100_000, max_output_tokens=4_096, max_requests=10),
            )
            capabilities = self._adapter.probe()
            session = self._adapter.start(assignment, ContextManifest(
                id=uuid5(attempt.id, "context"), identity=identity, graph_revision=snapshot.graph_revision,
                evidence_ids=(), content_hash=sha256(b"execution-context").hexdigest(),
            ), manifest)
            current = self._current_task(project_id, task.id)
            updated = self._scheduler.record_attempt(
                project_id, task.id, attempt.id, ExecutionState.RUNNING, expected_version=current.version,
                provider=self._provider, session_id=session.session_id,
            )
            observed = tuple(event.kind for event in self._adapter.events(session))
            final = observed[-1] if observed else "unknown"
            terminal = {
                "completed": ExecutionState.COMPLETED, "failed": ExecutionState.FAILED,
                "canceled": ExecutionState.CANCELED, "unknown": "unknown",
            }.get(final)
            if terminal is not None:
                updated = self._scheduler.record_attempt(
                    project_id, task.id, attempt.id, terminal, expected_version=updated.version,
                    reason=f"worker_{final}" if terminal in {ExecutionState.FAILED, "unknown"} else None,
                )
            self._publish_dispatch(
                project_id, updated, attempt, base, snapshot, session, manifest.grant, capabilities,
            )
        except Exception as error:
            self._observe_unknown(project_id, task.id, attempt.id, f"dispatch_failed:{type(error).__name__}")
            raise
        return DispatchDecision(
            task_id=task.id, attempt_id=attempt.id, snapshot_id=snapshot.id, base_snapshot_id=base.id,
            ref=task.target_ref, commit_sha=snapshot.commit_sha, session_id=session.session_id,
            provider=self._provider, capability_ids=manifest.grant.capability_ids,
            granted_paths=manifest.grant.allowed_paths, capabilities=capabilities,
        )

    def _minimum_capabilities(self, paths: tuple[RepoPath, ...]) -> Selection:
        available = {item.id for item in getattr(self._capabilities, "catalog", ())}
        required: tuple[CapabilityId, ...] = (READ_SOURCE.id,) if paths else ()
        minimum = tuple(item for item in required if not available or item in available)
        return Selection(capability_ids=minimum, reason_code="minimum_required")

    def _publish_dispatch(
        self, project_id: UUID, task: Task, attempt: Attempt, base: Snapshot, snapshot: Snapshot,
        session: SessionRef, grant: Grant, capabilities: ProviderCapabilities,
    ) -> None:
        with self._database.transaction(project_id) as repos:
            for event in self._adapter.events(session):
                if event.usage is not None:
                    repos.usage.add(event.usage, attempt_id=attempt.id)
            repos.events.append(
                "agent.state.changed",
                {
                    "task_id": str(task.id), "attempt_id": str(attempt.id), "state": "running",
                    "base_snapshot_id": str(base.id), "worktree_snapshot_id": str(snapshot.id),
                    "ref": snapshot.ref, "commit_sha": snapshot.commit_sha,
                    "worktree_id": str(snapshot.worktree_id), "session_id": session.session_id,
                    "provider": self._provider, "capability_ids": list(grant.capability_ids),
                    "granted_paths": list(grant.allowed_paths), "grant_id": str(grant.id),
                    "capabilities": capabilities.model_dump(mode="json"),
                },
                run_id=task.run_id, ref=snapshot.ref, snapshot_id=snapshot.id,
                graph_revision=snapshot.graph_revision,
            )
            repos.events.append(
                "usage.recorded",
                {"attempt_id": str(attempt.id), "provider": self._provider,
                 "count_source": capabilities.usage_count_source},
                run_id=task.run_id, ref=base.ref, snapshot_id=base.id,
            )

    def cancel(self, project_id: UUID, task_id: UUID, expected_version: int) -> Task:
        with self._database.read(project_id) as repos:
            task = repos.tasks.get(task_id)
            if task is None:
                raise SchedulerError("task_not_found", "Task does not exist in this project")
            active = [item for item in repos.attempts.for_task(task_id) if item.state not in TERMINAL]
        if not active:
            return self._scheduler.control(
                project_id, task_id, "cancel", expected_version=expected_version,
            )
        attempt = max(active, key=lambda item: (item.created_at, item.id))
        if attempt.session_id:
            self._adapter.cancel(SessionRef(
                provider=self._provider, session_id=attempt.session_id, attempt_id=attempt.id,
            ))
        current = self._current_task(project_id, task_id)
        return self._scheduler.record_attempt(
            project_id, task_id, attempt.id, ExecutionState.CANCELED,
            expected_version=current.version, reason="operator_cancel",
        )

    def reconcile(self, project_id: UUID) -> tuple[Task, ...]:
        observed_snapshots = self._workspace.reconcile()
        with self._database.read(project_id) as repos:
            tasks = {task.id: task for task in repos.tasks.list()}
            active = [
                attempt for attempt in repos.attempts.list()
                if attempt.state not in TERMINAL and attempt.task_id in tasks
            ]
        updated: dict[UUID, Task] = {}
        for attempt in active:
            task = tasks[attempt.task_id]
            snapshot_unavailable = observed_snapshots.get(attempt.worktree_id) is None
            session = SessionRef(
                provider=self._provider, session_id=attempt.session_id, attempt_id=attempt.id,
            ) if attempt.session_id else None
            if task.execution_state == ExecutionState.CANCELED:
                if session is not None:
                    self._adapter.cancel(session)
                state, reason = ExecutionState.CANCELED, "cancel_confirmed"
            elif snapshot_unavailable:
                state, reason = "unknown", "snapshot_unavailable"
            elif session is None:
                state, reason = "unknown", "session_unobserved"
            else:
                observed = self._observer.observe(session)
                state = {
                    "running": ExecutionState.RUNNING, "completed": ExecutionState.COMPLETED,
                    "failed": ExecutionState.FAILED, "unknown": "unknown",
                }[observed]
                reason = "worker_unobserved" if state == "unknown" else (
                    "worker_failed" if state == ExecutionState.FAILED else None
                )
            current = self._current_task(project_id, task.id)
            if current.version != task.version or state == attempt.state:
                continue
            try:
                updated[task.id] = self._scheduler.record_attempt(
                    project_id, task.id, attempt.id, state, expected_version=current.version,
                    provider=self._provider, reason=reason,
                )
            except SchedulerError:
                # Keep the actual unknown state; do not guess a transition.
                continue
        return tuple(
            updated[task.id] if task.id in updated else tasks[task.id]
            for task in sorted(tasks.values(), key=lambda item: str(item.id))
        )

    def _current_task(self, project_id: UUID, task_id: UUID) -> Task:
        with self._database.read(project_id) as repos:
            task = repos.tasks.get(task_id)
        if task is None:
            raise SchedulerError("task_not_found", "Task does not exist in this project")
        return task

    def _observe_unknown(self, project_id: UUID, task_id: UUID, attempt_id: UUID, reason: str) -> None:
        try:
            current = self._current_task(project_id, task_id)
            self._scheduler.record_attempt(
                project_id, task_id, attempt_id, "unknown", expected_version=current.version, reason=reason,
            )
        except (SchedulerError, WriteConflict):
            pass
