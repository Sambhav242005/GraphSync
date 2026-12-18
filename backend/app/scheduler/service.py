"""Durable task readiness and execution transitions."""

import json
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID, uuid4, uuid5

from pydantic import JsonValue

from app.contracts.domain import ExecutionState as Execution, Harness, IntegrationState as Integration, Stage, Task
from app.contracts.ports import VerificationResult
from app.db import Attempt, Database, Run, UnitOfWork, WriteConflict
from app.db.records import LocalCandidate, LocalOutput

from .dag import SchedulerError, ordered_tasks

ACTIVE_RUNS = {Execution.READY, Execution.RUNNING}
DEPENDENCY_STATES = {Execution.QUEUED, Execution.READY}
ATTEMPT_STAGES = {Stage.IDENTIFY, Stage.BUILD, Stage.OPTIMIZE}
TERMINAL_ATTEMPTS = {Execution.COMPLETED, Execution.FAILED, Execution.CANCELED}
DEFAULT_MAX_ATTEMPTS = 3
AttemptState = Execution | Literal["unknown"]
ATTEMPT_TRANSITIONS = {
    Execution.QUEUED: {Execution.RUNNING, Execution.FAILED, Execution.CANCELED, "unknown"},
    Execution.RUNNING: TERMINAL_ATTEMPTS | {Execution.PAUSED, "unknown"},
    Execution.PAUSED: TERMINAL_ATTEMPTS | {Execution.RUNNING, "unknown"},
    "unknown": TERMINAL_ATTEMPTS | {Execution.RUNNING, Execution.PAUSED},
}
INTEGRATION_TRANSITIONS = {
    Integration.PENDING: {Integration.PROPOSED},
    Integration.PROPOSED: {Integration.CHECKING, Integration.BLOCKED},
    Integration.CHECKING: {Integration.VERIFIED, Integration.BLOCKED},
    Integration.VERIFIED: {Integration.MERGED, Integration.BLOCKED},
    Integration.BLOCKED: {Integration.PROPOSED},
}


def _event(repos: UnitOfWork, task: Task, action: str, **details: JsonValue) -> None:
    repos.events.append(
        "task.changed", {
            "task_id": str(task.id), "version": task.version, "stage": task.stage.value,
            "execution_state": task.execution_state.value,
            "integration_state": task.integration_state.value, "blocker": task.blocker,
            "action": action, **details,
        }, run_id=task.run_id, ref=task.target_ref,
    )


def _change(repos: UnitOfWork, task: Task, action: str, *, details: dict[str, JsonValue] | None = None,
            **changes: object) -> Task:
    updated = Task.model_validate({**task.model_dump(), **changes, "version": task.version + 1})
    repos.tasks.update(updated, expected_version=task.version)
    if action != "readiness_updated":
        repos.workers.discard(task.id)
    _event(repos, updated, action, **(details or {}))
    return updated


def _tasks(repos: UnitOfWork) -> dict[UUID, Task]:
    return {task.id: task for task in repos.tasks.list()}


def _require_task(repos: UnitOfWork, task_id: UUID, expected_version: int) -> Task:
    task = repos.tasks.get(task_id)
    if task is None:
        raise SchedulerError("task_not_found", "Task does not exist in this project")
    if task.version != expected_version:
        raise WriteConflict("Task version changed")
    return task


def _active_run(task: Task, runs: dict[UUID, Run]) -> bool:
    run = runs.get(task.run_id)
    return run is not None and run.state in ACTIVE_RUNS


def _run_for_attempt(repos: UnitOfWork, task: Task) -> Run:
    run = repos.runs.get(task.run_id) if task.run_id is not None else None
    if run is None or run.state not in ACTIVE_RUNS:
        raise SchedulerError("inactive_run", "An active run is needed to reserve an attempt")
    return run


def _require_attempt_capacity(run: Run, attempts: list[Attempt]) -> int:
    maximum = run.budgets.get("max_attempts", DEFAULT_MAX_ATTEMPTS)
    if type(maximum) is not int or maximum < 1:
        raise SchedulerError("invalid_attempt_budget", "max_attempts must be a positive integer")
    if len(attempts) >= maximum:
        raise SchedulerError("retry_budget_exhausted", f"All {maximum} attempts for this task are used")
    return maximum


def _has_active_attempt(attempts: list[Attempt]) -> bool:
    return any(attempt.state not in TERMINAL_ATTEMPTS for attempt in attempts)


def enqueue_repair(repos: UnitOfWork, task: Task, attempt: Attempt, *, evidence: dict[str, JsonValue],
                   review_hash: str | None = None) -> Task:
    """Reopen a reviewed output and issue a single ticket in the caller's transaction."""
    if _require_task(repos, task.id, task.version) != task:
        raise WriteConflict("The reviewed task changed.")
    failed_check = (task.stage, task.execution_state) == (Stage.BUILD, Execution.FAILED)
    failed_merge = (task.stage, task.execution_state, task.integration_state) == (
        Stage.OPTIMIZE, Execution.COMPLETED, Integration.BLOCKED)
    attempts = repos.attempts.for_task(task.id)
    if review_hash:
        proposal = repos.local_proposals.get(attempt.id)
        if (task.execution_state != Execution.PAUSED or attempt.state != Execution.PAUSED
                or not proposal or proposal.preview_hash != review_hash or task.harness != "codex"
                or attempt.provider != "codex-repository" or repos.attempts.latest(task.id) != attempt
                or _has_active_attempt(a for a in attempts if a.id != attempt.id)):
            raise SchedulerError("invalid_transition", "Review the current proposal before requesting a repair.")
        repos.attempts.update(attempt.model_copy(update=dict(state=Execution.FAILED, finished_at=datetime.now(timezone.utc))))
    elif (not (failed_check or failed_merge) or task.harness != "codex" or attempt.provider != "codex-repository"
            or repos.attempts.latest(task.id) != attempt or attempt.state != Execution.COMPLETED
            or not repos.local_outputs.get(attempt.id) or _has_active_attempt(attempts)):
        raise SchedulerError("invalid_transition", "This task has no failed reviewed output to repair.")
    _require_attempt_capacity(_run_for_attempt(repos, task), attempts)
    if _waiting_for(task, _tasks(repos)):
        raise SchedulerError("dependency_unmet", "Task dependencies must be integrated before repair.")
    updated = _change(repos, task, "repair_scheduled", stage=Stage.BUILD, execution_state=Execution.READY,
                      integration_state=Integration.PENDING, blocker=None,
                      details={"previous_attempt_id": str(attempt.id), **evidence})
    repos.workers.enqueue(task.id)
    return updated


def _waiting_for(task: Task, tasks: dict[UUID, Task]) -> tuple[UUID, ...]:
    return tuple(
        dep for dep in task.dependency_ids
        if tasks[dep].stage != Stage.DONE or tasks[dep].integration_state != Integration.MERGED
    )


def _refresh(repos: UnitOfWork, tasks: dict[UUID, Task]) -> tuple[Task, ...]:
    runs = {run.id: run for run in repos.runs.list()}
    current = []
    for task_id in ordered_tasks(tasks):
        task = tasks[task_id]
        if task.execution_state in DEPENDENCY_STATES and task.stage in ATTEMPT_STAGES:
            waiting = _waiting_for(task, tasks)
            if not _active_run(task, runs):
                state, blocker = Execution.QUEUED, "Waiting for an active run"
            elif waiting:
                state, blocker = Execution.QUEUED, "Waiting for dependencies: " + ", ".join(map(str, waiting))
            else:
                state, blocker = Execution.READY, None
            if (state, blocker) != (task.execution_state, task.blocker):
                task = _change(repos, task, "readiness_updated", execution_state=state, blocker=blocker)
                tasks[task_id] = task
        current.append(task)
    return tuple(current)


def register_tasks(repos: UnitOfWork, tasks: Iterable[Task]) -> tuple[Task, ...]:
    """Add a task batch inside the caller's project transaction."""
    project = repos.projects.get()
    if project is None:
        raise SchedulerError("project_not_found", "Project does not exist")
    new = tuple(tasks)
    graph = _tasks(repos)
    for task in new:
        if task.project_id != project.id:
            raise SchedulerError("scope_mismatch", "Task is outside the project")
        if task.id in graph:
            raise SchedulerError("duplicate_task", "Task already exists in the project")
        if (task.stage, task.execution_state, task.integration_state, task.version, task.blocker) != (
            Stage.IDENTIFY, Execution.QUEUED, Integration.PENDING, 1, None,
        ):
            raise SchedulerError("invalid_initial_state", "New tasks must start in Identify and Queued")
        if task.run_id is not None and repos.runs.get(task.run_id) is None:
            raise SchedulerError("run_not_found", "Task run does not exist in this project")
        graph[task.id] = task
    ordered_tasks(graph)
    for task in new:
        repos.tasks.add(task)
        _event(repos, task, "registered")
    refreshed = {task.id: task for task in _refresh(repos, graph)}
    return tuple(refreshed[task.id] for task in new)


class Scheduler:
    def __init__(self, database: Database) -> None:
        self._database = database

    def register(self, project_id: UUID, tasks: Iterable[Task]) -> tuple[Task, ...]:
        with self._database.transaction(project_id) as repos:
            return register_tasks(repos, tasks)

    def refresh(self, project_id: UUID) -> tuple[Task, ...]:
        with self._database.transaction(project_id) as repos:
            return _refresh(repos, _tasks(repos))

    def ready(self, project_id: UUID, *, run_id: UUID | None = None) -> tuple[Task, ...]:
        """Return dispatchable work without repeating a reserved attempt."""
        with self._database.read(project_id) as repos:
            tasks = _tasks(repos)
            runs = {run.id: run for run in repos.runs.list()}
            return tuple(
                task for task_id in ordered_tasks(tasks)
                if (task := tasks[task_id]).stage in ATTEMPT_STAGES
                and task.execution_state == Execution.READY
                and (run_id is None or task.run_id == run_id)
                and _active_run(task, runs)
                and not _waiting_for(task, tasks)
                and not _has_active_attempt(repos.attempts.for_task(task_id))
            )

    def replace_dependencies(self, project_id: UUID, task_id: UUID, dependencies: tuple[UUID, ...], *,
                             expected_version: int) -> Task:
        with self._database.transaction(project_id) as repos:
            task = _require_task(repos, task_id, expected_version)
            if task.stage != Stage.IDENTIFY or task.execution_state not in DEPENDENCY_STATES:
                raise SchedulerError("invalid_transition", "Dependencies can only change before work starts")
            if _has_active_attempt(repos.attempts.for_task(task.id)):
                raise SchedulerError("attempt_active", "The task already has a reserved attempt")
            graph = _tasks(repos)
            graph[task.id] = Task.model_validate({**task.model_dump(), "dependency_ids": dependencies})
            ordered_tasks(graph)
            if dependencies != task.dependency_ids:
                graph[task.id] = _change(repos, task, "dependencies_changed", dependency_ids=dependencies)
            _refresh(repos, graph)
            return graph[task.id]

    def reserve_attempt(self, project_id: UUID, task_id: UUID, snapshot_id: UUID, *,
                        expected_version: int, provider: str | None = None, model: str | None = None,
                        ticket: UUID | None = None) -> tuple[Task, Attempt]:
        """Persist an attempt reservation before an adapter starts any work."""
        with self._database.transaction(project_id) as repos:
            task = _require_task(repos, task_id, expected_version)
            if ticket and not repos.workers.approved(task.id, ticket):
                raise SchedulerError("ticket_changed", "Scheduled task approval expired or was withdrawn.")
            if provider == "codex-repository" and repos.workers.occupied() >= 2:
                raise SchedulerError("workers_busy", "Both Codex workers are busy. Schedule this task for later.")
            if task.stage not in ATTEMPT_STAGES or task.execution_state != Execution.READY:
                raise SchedulerError("invalid_transition", "Only a ready coding task can reserve an attempt")
            graph = _tasks(repos)
            if _waiting_for(task, graph):
                raise SchedulerError("dependency_unmet", "Task dependencies must be integrated first")
            run = _run_for_attempt(repos, task)
            attempts = repos.attempts.for_task(task.id)
            if _has_active_attempt(attempts):
                raise SchedulerError("attempt_active", "The task already has a reserved attempt")
            maximum = _require_attempt_capacity(run, attempts)
            snapshot = repos.snapshots.get(snapshot_id)
            if snapshot is None or snapshot.state == "unavailable":
                raise SchedulerError("snapshot_unavailable", "The requested project snapshot is unavailable")
            if provider == "codex-repository" and snapshot.ref.startswith("refs/heads/factory/integration/"):
                # Serialized with the publication claim. A reservation cannot slip
                # between the last review check and the compare-and-swap Git update.
                if any(c.target_ref == snapshot.ref and c.expected_target_sha == snapshot.commit_sha
                       for state in ("publishing", "published") for c in repos.merge_candidates.listing(state)):
                    raise SchedulerError("target_advancing", "The integration branch is advancing. Refresh and retry.")
            attempt = Attempt(
                id=uuid4(), project_id=project_id, task_id=task.id, run_id=run.id,
                snapshot_id=snapshot.id, worktree_id=snapshot.worktree_id, provider=provider, model=model,
                created_at=datetime.now(timezone.utc),
            )
            previous = repos.attempts.latest(task.id) if ticket else None
            repos.attempts.add(attempt)
            if ticket and previous and provider == "codex-repository":
                parked = repos.workers.load(previous.id, review=True)
                if parked and parked.get("ticket") == str(ticket):
                    if (previous.snapshot_id != snapshot.id or previous.run_id != run.id
                            or parked["version"] != task.version):
                        raise SchedulerError("scope_mismatch", "Repair input changed. Review the current task.")
                    parked.pop("ticket")
                    parked.pop("grant")
                    parked["followup"] = str(previous.id)
                    parked["version"] = task.version + 1
                    parked["preview"] = parked.pop("review_hash")
                    repos.workers.save(attempt, parked)
                    repos.workers.clear(previous.id)
            updated = _change(repos, task, "attempt_reserved", details={
                "attempt_id": str(attempt.id), "snapshot_id": str(snapshot.id),
                "attempt_number": len(attempts) + 1, "max_attempts": maximum,
            })
            return updated, attempt

    def record_attempt(self, project_id: UUID, task_id: UUID, attempt_id: UUID, state: AttemptState, *,
                       expected_version: int, reason: str | None = None, provider: str | None = None,
                       session_id: str | None = None, output_snapshot_id: UUID | None = None,
                       question: str | None = None, answer: str | None = None) -> Task:
        """Persist an observed adapter state. This method issues no host commands."""
        with self._database.transaction(project_id) as repos:
            task = _require_task(repos, task_id, expected_version)
            attempt = repos.attempts.get(attempt_id)
            if attempt is None or attempt.task_id != task.id:
                raise SchedulerError("attempt_not_found", "Attempt does not belong to the task")
            if state not in ATTEMPT_TRANSITIONS.get(attempt.state, ()):
                raise SchedulerError("invalid_transition", f"Cannot change attempt from {attempt.state} to {state}")
            if state in {Execution.FAILED, "unknown"} and not reason:
                raise SchedulerError("missing_reason", "A failed or unknown attempt needs an observation reason")
            attempt_update = Attempt.model_validate({
                **attempt.model_dump(), "state": state,
                "provider": provider or attempt.provider, "session_id": session_id or attempt.session_id,
                "finished_at": datetime.now(timezone.utc) if state in TERMINAL_ATTEMPTS else None,
            })
            local = repos.local_proposals.get(attempt.id)
            if state == Execution.COMPLETED and local and output_snapshot_id is None:
                raise SchedulerError("scope_mismatch", "Completion requires the reviewed output snapshot")
            if output_snapshot_id is not None:
                output = repos.snapshots.get(output_snapshot_id)
                if (state != Execution.COMPLETED or attempt.state != Execution.PAUSED
                        or not local or not output or output.overlay_hash or output.state == "unavailable"
                        or output.ref != "refs/heads/factory/edits/" + str(
                            uuid5(project_id, f"approved-edit:{local.preview_hash}"))):
                    raise SchedulerError("scope_mismatch", "Expected a reviewed local output")
                repos.local_outputs.add(LocalOutput(project_id=project_id, attempt_id=attempt.id,
                                                    snapshot_id=output_snapshot_id))
            repos.attempts.update(attempt_update)
            evidence = {}
            if question is not None or answer is not None:
                from app.knowledge.intake import KnowledgeIntake
                from app.knowledge.types import KnowledgeSubmission

                saved = repos.workers.load(attempt.id)
                if (attempt.provider != "codex-repository" or not saved or local or saved.get("decision")
                        or saved["version"] != task.version or saved["thread"] != attempt_update.session_id):
                    raise SchedulerError("scope_mismatch", "No matching saved worker session.")
                if question and state == Execution.PAUSED and answer is None and not saved.get("question"):
                    saved.update(question=question, pending=False)
                elif answer and state == Execution.RUNNING and saved.get("question") and question is None:
                    _run_for_attempt(repos, task)
                    if repos.workers.occupied() > 2:  # Includes this transition in the current transaction.
                        raise SchedulerError("workers_busy", "Both workers are busy. Try again when a slot opens.")
                    decision = dict(question=saved.pop("question"), answer=answer)
                    record = KnowledgeIntake(self._database, project_id).record(repos, KnowledgeSubmission(
                        snapshot_id=attempt.snapshot_id, ref=task.target_ref, kind="decision", task_id=task.id,
                        attempt_id=attempt.id, content=json.dumps(decision, ensure_ascii=False)))
                    from app.knowledge.decisions import record_clarification
                    record_clarification(repos, record.evidence, task, attempt, decision)
                    evidence["decision_id"] = str(record.evidence.id)
                    saved.update(decision=decision, turn=saved["turn"] + 1, answered=True)
                else:
                    raise SchedulerError("invalid_transition", "This attempt cannot accept a clarification.")
                saved["version"] = task.version + 1
                repos.workers.save(attempt, saved)
            elif state == Execution.RUNNING and attempt.state == Execution.QUEUED:
                saved = repos.workers.load(attempt.id)
                if saved and saved.get("followup"):
                    if saved["version"] != task.version:
                        raise WriteConflict("The repair task changed before dispatch.")
                    repos.workers.save(attempt, {**saved, "version": task.version + 1})
            elif state != Execution.RUNNING and not (
                local and state in (Execution.PAUSED, Execution.COMPLETED)
                and repos.workers.load(attempt.id, review=True)
            ):
                repos.workers.clear(attempt.id)
            stage = Stage.BUILD if task.stage == Stage.IDENTIFY else task.stage
            task_state = state
            if state == "unknown":
                task_state = Execution.BLOCKED
            elif state == Execution.COMPLETED:
                stage, task_state = Stage.TEST, Execution.READY
            elif state == Execution.FAILED:
                stage = Stage.BUILD
            return _change(
                repos, task, "attempt_observed", stage=stage, execution_state=task_state, blocker=reason,
                details={"attempt_id": str(attempt.id), "attempt_state": state, **evidence},
            )

    def retry(self, project_id: UUID, task_id: UUID, *, expected_version: int) -> Task:
        with self._database.transaction(project_id) as repos:
            task = _require_task(repos, task_id, expected_version)
            if task.execution_state != Execution.FAILED:
                raise SchedulerError("invalid_transition", "Only a failed task can be retried")
            attempts = repos.attempts.for_task(task.id)
            if _has_active_attempt(attempts):
                raise SchedulerError("attempt_active", "The task already has a reserved attempt")
            _require_attempt_capacity(_run_for_attempt(repos, task), attempts)
            return _change(repos, task, "retry_ready", stage=Stage.BUILD, execution_state=Execution.READY,
                           blocker=None)

    def control(self, project_id: UUID, task_id: UUID, action: Literal["pause", "resume", "cancel", "reassign", "set_harness"], *,
                expected_version: int, owner_id: UUID | None = None, harness: Harness | None = None) -> Task:
        """Change a task with no live worker. Live controls require observed adapter state."""
        with self._database.transaction(project_id) as repos:
            task = _require_task(repos, task_id, expected_version)
            if _has_active_attempt(repos.attempts.for_task(task.id)):
                raise SchedulerError("attempt_active", "Wait for the worker to confirm its state")
            if action == "set_harness":
                if (harness is None or task.stage not in ATTEMPT_STAGES or task.execution_state not in
                        {Execution.READY, Execution.QUEUED, Execution.PAUSED, Execution.FAILED}):
                    raise SchedulerError("invalid_transition", "Harness changes require an idle coding task")
                return _change(repos, task, action, harness=harness, details={"harness": harness})
            allowed = {
                "pause": {Execution.QUEUED, Execution.READY},
                "resume": {Execution.PAUSED},
                "cancel": {Execution.QUEUED, Execution.READY, Execution.PAUSED, Execution.FAILED, Execution.BLOCKED},
                "reassign": {Execution.QUEUED, Execution.READY, Execution.PAUSED},
            }
            if task.execution_state not in allowed.get(action, ()):
                raise SchedulerError("invalid_transition", f"Cannot {action} a {task.execution_state} task")
            if action == "reassign":
                return _change(repos, task, action, owner_id=owner_id)
            states = {"pause": Execution.PAUSED, "resume": Execution.QUEUED, "cancel": Execution.CANCELED}
            state = Execution.READY if action == "resume" and task.stage == Stage.TEST else states[action]
            updated = _change(repos, task, action, execution_state=state, blocker=None)
            if action == "resume":
                graph = _tasks(repos)
                _refresh(repos, graph)
                return graph[task.id]
            return updated

    def record_verification(self, project_id: UUID, task_id: UUID, report: VerificationResult, *,
                            expected_version: int) -> Task:
        """Record this attempt's actual verifier output and update the repair stage."""
        with self._database.transaction(project_id) as repos:
            task = _require_task(repos, task_id, expected_version)
            if (task.stage, task.execution_state) != (Stage.TEST, Execution.READY):
                raise SchedulerError("invalid_transition", "The task is not awaiting verification")
            if not report.checks:
                raise SchedulerError("missing_verification", "At least one configured check result is required")
            attempts = repos.attempts.for_task(task.id)
            attempt = max(attempts, key=lambda item: (item.created_at, item.id), default=None)
            snapshot = repos.snapshots.get(report.snapshot_id)
            if attempt is None or attempt.state != Execution.COMPLETED or snapshot is None:
                raise SchedulerError("missing_verification", "Verification needs a completed attempt and snapshot")
            output = repos.local_outputs.get(attempt.id)
            if output and snapshot.id != output.snapshot_id:
                raise SchedulerError("scope_mismatch", "Verification must cover the exact reviewed output")
            initial = repos.snapshots.get(output.snapshot_id if output else attempt.snapshot_id)
            if (initial is None or snapshot.state == "unavailable" or snapshot.ref != initial.ref
                    or snapshot.worktree_id != initial.worktree_id):
                raise SchedulerError("scope_mismatch", "Verification must use the attempt's ref and worktree")
            passed = all(check.state == "exited" and check.exit_code == 0 for check in report.checks)
            evidence = repos.events.append(
                "verification.completed", {
                    "task_id": str(task.id), "attempt_id": str(attempt.id), "passed": passed,
                    "checks": [check.model_dump(mode="json") for check in report.checks],
                }, run_id=task.run_id, snapshot_id=snapshot.id, graph_revision=snapshot.graph_revision,
            )
            return _change(
                repos, task, "verification_recorded", details={"verification_seq": evidence.seq},
                stage=Stage.OPTIMIZE if passed else Stage.BUILD,
                execution_state=Execution.COMPLETED if passed else Execution.FAILED,
                blocker=None if passed else "Configured verification checks failed",
            )

    def request_optimization(self, project_id: UUID, task_id: UUID, *, expected_version: int) -> Task:
        with self._database.transaction(project_id) as repos:
            task = _require_task(repos, task_id, expected_version)
            if (task.stage, task.execution_state, task.integration_state) != (
                Stage.OPTIMIZE, Execution.COMPLETED, Integration.PENDING,
            ):
                raise SchedulerError("invalid_transition", "Optimization requires verified branch-local work")
            _require_attempt_capacity(_run_for_attempt(repos, task), repos.attempts.for_task(task.id))
            return _change(repos, task, "optimization_ready", execution_state=Execution.READY, blocker=None)

    def record_integration(self, project_id: UUID, task_id: UUID, state: Integration, candidate_id: UUID, *,
                           expected_version: int, reason: str | None = None) -> Task:
        """Apply a trusted merge service outcome after its candidate gates complete."""
        with self._database.transaction(project_id) as repos:
            task = _require_task(repos, task_id, expected_version)
            if (task.stage, task.execution_state) != (Stage.OPTIMIZE, Execution.COMPLETED):
                raise SchedulerError("invalid_transition", "Integration requires verified branch-local work")
            if state not in INTEGRATION_TRANSITIONS.get(task.integration_state, ()):
                raise SchedulerError(
                    "invalid_transition", f"Cannot change integration from {task.integration_state} to {state}",
                )
            latest = max(repos.attempts.for_task(task_id), key=lambda a: (a.created_at, a.id), default=None)
            output = repos.local_outputs.get(latest.id) if latest else None
            if output:
                candidate = repos.merge_candidates.get(candidate_id)
                link = repos.local_candidates.latest(latest.id)
                if state == Integration.PROPOSED:
                    if not candidate or candidate.state not in {"checking", "blocked", "stale"}:
                        raise SchedulerError("scope_mismatch", "Expected a newly prepared merge candidate")
                    link = LocalCandidate(project_id=project_id, candidate_id=candidate_id,
                                          attempt_id=latest.id, task_version=task.version + 1)
                    repos.local_candidates.add(link)
                if (not link or link.candidate_id != candidate_id or not candidate
                        or candidate.source_snapshot_id != output.snapshot_id
                        or candidate.target_ref != task.target_ref
                        or (state == Integration.VERIFIED and candidate.state != "verified")
                        or (state == Integration.MERGED and candidate.state != "published")):
                    raise SchedulerError("scope_mismatch", "Candidate does not match the checked local output")
            if state == Integration.BLOCKED and not reason:
                raise SchedulerError("missing_reason", "A blocked integration needs an observation reason")
            updated = _change(
                repos, task, "integration_recorded", details={"candidate_id": str(candidate_id), "reason": reason},
                integration_state=state, stage=Stage.DONE if state == Integration.MERGED else task.stage,
                blocker=reason if state == Integration.BLOCKED else None,
            )
            if state == Integration.MERGED:
                _refresh(repos, _tasks(repos))
            return updated
