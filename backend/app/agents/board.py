"""Local board commands bound to one approved, versioned task."""

from collections import Counter
from pathlib import PurePosixPath
from time import time
from subprocess import SubprocessError
from typing import Literal
from uuid import UUID

from pydantic import Field

from app.workspace.git import GitError
from app.contracts.domain import CommitSha, Contract, Harness, Positive, RepoPath, Task
from app.knowledge.graph import GraphService
from app.knowledge.graph_types import IndexGraphRequest
from app.db import WriteConflict
from app.projects.service import ProjectError, ProjectService
from app.scheduler import SchedulerError

from . import control
from .dispatch import Job, _run, apply_proposal, recover
from .harnesses import ACCOUNT_MODELS
from .local import Blocked, validate_pair
from .repairs import schedule as schedule_repair
from .routing import RoutingTrace
from .workflow import ready


class Target(Contract):
    path: RepoPath
    symbol: str
    test: RepoPath


class HarnessCommand(IndexGraphRequest):
    action: Literal["options", "run", "review", "approve", "reject", "repository", "recover", "output",
                    "verify", "candidate", "merge", "stop", "answer", "dismiss", "repair"]
    repair_on_failure: bool | None = Field(default=None, strict=True)
    repair_feedback: str | None = Field(default=None, max_length=2000)
    answer: str | None = Field(default=None, max_length=2000)
    expected_version: Positive
    harness: Harness
    target: Target | None = None
    attempt_id: UUID | None = None
    preview_hash: str | None = None
    candidate_id: UUID | None = None
    candidate_sha: CommitSha | None = None


class HarnessResult(Contract):
    task: Task
    targets: tuple[Target, ...] = ()
    model: str | None = None
    attempt_id: UUID | None = None
    preview_hash: str | None = None
    skills: tuple[str, ...] = ()
    tests: tuple[str, ...] = ()
    patch: str | None = None
    test: str | None = None
    branch: str | None = None
    commit: str | None = None
    verification: str | None = None
    repair_notice: str | None = None
    repair_until: int | None = None
    progress: str | None = None
    worker: Literal["active", "stopping", "absent", "recovering"] | None = None
    question: str | None = None
    answer_until: int | None = None
    resumes: int = 0
    coding_tokens: int | None = None
    coding_model: str | None = None
    managed_target: str | None = None
    candidate_id: UUID | None = None
    candidate_sha: CommitSha | None = None
    commands: tuple[str, ...] = ()
    repairs: int = 0
    session_turns: int = 0
    source_reads: int = 0
    routing: tuple[RoutingTrace, ...] = ()


def _targets(db, project, scope, task):
    pairs = {}
    for path in task.planned_paths:
        module = PurePosixPath(path)
        for test in task.planned_paths:
            sibling = PurePosixPath(test)
            if sibling.parent == module.parent:
                try:
                    validate_pair(module.name, sibling.name)
                except Blocked:
                    continue
                pairs.setdefault(path, []).append(test)
    if not pairs:
        raise Blocked("Plan a Python module with test_*.py or a JavaScript module with *.test.js in the same folder.")
    nodes = GraphService(db, ProjectService(db)).index(project, scope).nodes
    paths = {n.path for n in nodes}
    counts = Counter((n.path, n.name) for n in nodes if n.kind == "definition" and n.evidence and n.path in pairs)
    choices = []
    for (path, symbol), count in counts.items():
        for test in pairs[path]:
            if count == 1 and test in paths:
                choices.append(Target(path=path, symbol=symbol, test=test))
                if len(choices) > 500:
                    raise Blocked("Narrow the planned files to at most 500 definition and test pairs.")
    if not choices:
        raise Blocked("No unique indexed definition and sibling test found at this revision.")
    return tuple(choices)


def _integration(db, task, scope, command):
    from .release import _checked_target, _diff, candidate_for, publish, verify
    from .repository import _policy
    project = task.project_id
    with db.read(project) as repos:
        repo = repos.projects.get()
        attempt = max(repos.attempts.for_task(task.id), key=lambda a: (a.created_at, a.id), default=None)
        if not attempt or attempt.provider != "codex-repository" or attempt.state != "completed":
            if command.action == "output":
                return HarnessResult(task=task)
            raise Blocked("No approved repository changes for this task.")
        output = repos.local_outputs.get(attempt.id)
        source = repos.snapshots.get(output.snapshot_id) if output else None
        if not source:
            raise Blocked("The reviewed output is unavailable.")
        managed = repo.integration_ref == scope.ref and scope.ref.startswith("refs/heads/factory/integration/")
        if command.action != "output":
            _policy(repos, task)
            if command.attempt_id != attempt.id:
                raise Blocked("Review the current branch before continuing.")
            if scope.snapshot_id != attempt.snapshot_id:
                if not managed:
                    raise Blocked("The target moved since this run. Run a new task against its current revision.")
                _checked_target(repos, task, attempt, scope.commit_sha)
        if command.action in ("candidate", "merge") and not managed:
            raise Blocked("Only the dedicated project integration branch can be updated.")
        if command.action == "merge":
            link = repos.local_candidates.latest(attempt.id)
            candidate = repos.merge_candidates.get(link.candidate_id) if link else None
            if (not candidate or not command.candidate_sha or
                    (candidate.id, candidate.candidate_sha, candidate.expected_target_sha, candidate.source_sha)
                    != (command.candidate_id, command.candidate_sha, scope.commit_sha, source.commit_sha)):
                raise Blocked("Review this task's exact merge candidate before approval.")
    details = {}
    if command.action == "verify":
        verify(db, project, attempt.id, expected=task)
    elif command.action == "candidate":
        candidate = candidate_for(db, project, attempt.id, expected=task, target_sha=scope.commit_sha)
        if candidate.state in ("verified", "approved"):
            with db.read(project) as repos:
                proposal = repos.local_proposals.get(attempt.id)
            details.update(candidate_id=candidate.id, candidate_sha=candidate.candidate_sha,
                           patch="\n".join(_diff(db, repo, proposal, candidate)))
    elif command.action == "merge":
        publish(db, project, command.candidate_id, scope.ref, lambda sha: sha == command.candidate_sha, expected=task)
    with db.read(project) as repos:
        updated = repos.tasks.get(task.id)
    verified = updated.stage in ("optimize", "done") and updated.execution_state == "completed"
    status = "Branch tests passed." if verified else "Branch verification pending."
    if updated.blocker == "Configured verification checks failed":
        status = "Branch checks failed. Review the evidence and retry the task."
    return HarnessResult(task=updated, branch=source.ref, commit=source.commit_sha, attempt_id=attempt.id,
                         managed_target=scope.ref if managed else None, verification=status, **details)


def _clarification(db, task, scope, command):
    from app.scheduler import Scheduler
    from .context import safe_text
    from .dispatch import _exclusive
    from .access import pending_problem, policy, require_live
    from .repository import AWAITING, PROVIDER, _policy

    project = task.project_id
    with _exclusive(db, task.id):
        with db.read(project) as repos:
            attempt = next((a for a in repos.attempts.for_task(task.id)
                            if a.state == "paused" and a.provider == PROVIDER), None)
            saved = repos.workers.load(attempt.id) if attempt else None
            if (task.blocker != AWAITING or task.execution_state != "paused" or not saved
                    or not saved.get("question") or saved["version"] != task.version):
                raise Blocked("This task has no pending question.")
            until = int(attempt.created_at.timestamp() + policy(repos)[1].minutes * 60)
            if command.action == "output":
                return HarnessResult(task=task, attempt_id=attempt.id, question=saved["question"],
                                     answer_until=until if attempt.snapshot_id == scope.snapshot_id and not
                                     pending_problem(repos, attempt.id, time()) else None)
            if command.attempt_id != attempt.id:
                raise Blocked("Review the current question before responding.")
            if command.action == "answer":
                require_live(repos, attempt.id)
                if attempt.snapshot_id != scope.snapshot_id or time() >= until or saved["policy"] != _policy(repos, task):
                    raise Blocked("The revision, policy or time limit changed. Dismiss and retry this task.")
                answer = (command.answer or "").strip()
                if not answer or not safe_text(answer):
                    raise Blocked("Enter a clarification without sensitive values.")
        scheduler = Scheduler(db)
        if command.action == "dismiss":
            updated = scheduler.record_attempt(project, task.id, attempt.id, "failed",
                                               expected_version=task.version, reason="Operator dismissed the question")
        else:
            updated = scheduler.record_attempt(project, task.id, attempt.id, "running",
                                               expected_version=task.version, answer=answer)
        return HarnessResult(task=updated)


def _repair(db, task, command):
    updated = schedule_repair(db, task, command, command.attempt_id)
    return HarnessResult(task=updated, repair_notice="Codex repair scheduled on this task. Review the next proposal.")


def execute(db, project, task_id, command: HarnessCommand, background=None) -> HarnessResult:
    if command.repair_on_failure and (command.harness != "codex" or
                                      command.action not in ("approve", "verify", "candidate")):
        raise Blocked("Automatic repair applies only to Codex branch or candidate checks.")
    result = _execute(db, project, task_id, command, background)
    if (command.repair_on_failure and result.attempt_id == command.attempt_id
            and (result.task.execution_state == "failed" or result.task.integration_state == "blocked")):
        try:
            return _repair(db, result.task, command)
        except (Blocked, SchedulerError, ProjectError, WriteConflict) as error:
            return result.model_copy(update={"repair_notice": f"Repair not scheduled. {error}"})
    return result


def _execute(db, project, task_id, command, background):
    from .repository import AWAITING
    board = ProjectService(db).board(project, command.snapshot_id, command.ref, command.commit_sha)
    task = next((item for item in board.tasks if item.id == task_id), None)
    if not task or task.version != command.expected_version or task.harness != command.harness:
        raise Blocked("Task version or harness changed. Refresh the board.")
    scope = IndexGraphRequest(snapshot_id=command.snapshot_id, ref=command.ref, commit_sha=command.commit_sha)
    if command.action in ("answer", "dismiss") or (command.action == "output" and task.blocker == AWAITING):
        return _clarification(db, task, scope, command)
    if command.action == "repair":
        return _repair(db, task, command)
    if command.action == "repository":
        from .repository import start
        return HarnessResult(task=start(db, task, scope, background))
    if command.action == "stop":
        if task.execution_state != "running" or task.harness != "codex":
            raise Blocked("Select a running Codex task.")
        with db.transaction(project) as repos:
            if repos.tasks.get(task.id) != task:
                raise Blocked("The task changed. Refresh the board.")
            control.request_stop(task)
            for active in repos.attempts.for_task(task.id):
                if active.state == "running":
                    repos.workers.clear(active.id)
        return HarnessResult(task=task, worker="stopping")
    if command.action in ("output", "verify", "candidate", "merge"):
        if command.action == "output" and task.execution_state == "running":
            from .repository import progress_for
            worker = control.status(project, task.id)
            with db.read(project) as repos:
                active = next((a for a in repos.attempts.for_task(task.id) if a.state == "running"), None)
                saved = repos.workers.load(active.id) if active else None
            if saved and worker == "absent":
                worker = "recovering"
            return HarnessResult(task=task, progress=progress_for(project, task.id), worker=worker,
                                 resumes=saved["resumes"] if saved else 0)
        try:
            return _integration(db, task, scope, command)
        except (GitError, OSError, SubprocessError):
            raise Blocked("Check that both branches exist and the integration branch is not checked out.") from None
    if command.action == "recover":
        if control.status(project, task.id) != "absent":
            raise Blocked("A live Codex worker still owns this task.")
        with db.read(project) as repos:
            active = next((a for a in repos.attempts.for_task(task.id) if a.snapshot_id == scope.snapshot_id
                           and a.provider == "codex-repository" and a.state in ("queued", "running")), None)
            if active and repos.workers.load(active.id):
                raise Blocked("GraphSync is recovering this Codex thread automatically.")
        if not active:
            raise Blocked("No interrupted Codex repository run.")
        return HarnessResult(task=recover(db, project, active.id, expected=task))
    model = ACCOUNT_MODELS.get(task.harness, "ministral-3:3b")
    if command.action in ("options", "run"):
        if ready(db, project, task_id) != (task, scope) or task.stage not in ("identify", "build", "optimize"):
            raise Blocked("Select a ready coding task on the revision pinned at run start.")
        targets = _targets(db, project, scope, task)
        if command.action == "options":
            return HarnessResult(task=task, targets=targets, model=model)
        target = command.target
        if not target or target not in targets:
            raise Blocked("Select a planned definition and test.")
        try:
            _run(db, project, Job(task_id, target.path, target.symbol, target.test), model, False,
                 expected=(task, scope))
        except (OSError, SubprocessError):
            raise Blocked("Check local Git, Docker and access to the pinned test runner.") from None
        with db.read(project) as repos:
            return HarnessResult(task=repos.tasks.get(task_id))

    with db.read(project) as repos:
        attempt = next((a for a in repos.attempts.for_task(task_id)
                        if a.state == "paused" and a.snapshot_id == scope.snapshot_id), None)
        saved = repos.local_proposals.get(attempt.id) if attempt else None
    if not saved or task.execution_state != "paused":
        raise Blocked("No checked proposal for this task and snapshot.")
    if command.action == "review":
        from .access import pending_problem
        details = {}
        with db.read(project) as repos:
            if repos.workers.load(attempt.id, review=True) and not pending_problem(repos, attempt.id, time()):
                details["repair_until"] = int(repos.grants.for_attempt(attempt.id)[0].expires_at.timestamp())
        apply_proposal(db, project, attempt.id, lambda _: False, expected=task,
                       inspect=lambda preview, test: details.update(
                           patch=preview.patch, test=test, skills=getattr(preview, "skills", ()),
                           tests=getattr(preview, "tests", ()), commands=getattr(preview, "commands", ()),
                           repairs=getattr(preview, "repairs", 0),
                           session_turns=getattr(preview, "session_turns", 0),
                           source_reads=getattr(preview, "source_reads", 0),
                           resumes=getattr(preview, "resumes", 0),
                           coding_tokens=getattr(preview, "coding_tokens", None),
                           coding_model=getattr(preview, "coding_model", None),
                           routing=getattr(preview, "routing", ())))
        return HarnessResult(task=task, attempt_id=attempt.id, preview_hash=saved.preview_hash,
                             model=attempt.model, **details)
    if (attempt.id, saved.preview_hash) != (command.attempt_id, command.preview_hash):
        raise Blocked("Review the current proposal before deciding.")
    if command.action == "reject":
        return HarnessResult(task=recover(db, project, attempt.id, reject=True, expected=task))
    result = apply_proposal(db, project, attempt.id, lambda digest: digest == command.preview_hash,
                            expected=task, inspect=lambda *_: None)
    verification = None
    if attempt.provider == "codex-repository":
        from .release import verify
        try:
            checked = verify(db, project, attempt.id)
            verification = ("Branch tests passed." if checked.execution_state == "completed" else
                            "Branch checks failed. Review the evidence and retry the task.")
        except Exception:
            verification = "Branch verification pending. Check the test suite before integration."
    with db.read(project) as repos:
        return HarnessResult(task=repos.tasks.get(task_id), branch=result.branch_ref, commit=result.commit_sha,
                             attempt_id=attempt.id, managed_target=scope.ref if (
                                 scope.ref.startswith("refs/heads/factory/integration/")
                                 and scope.ref == repos.projects.get().integration_ref) else None,
                             verification=verification)
