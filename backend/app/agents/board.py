"""Local board commands bound to one approved, versioned task."""

from collections import Counter
from pathlib import PurePosixPath
from subprocess import SubprocessError
from typing import Literal
from uuid import UUID

from app.contracts.domain import Contract, Harness, Positive, RepoPath, Task
from app.knowledge.graph import GraphService
from app.knowledge.graph_types import IndexGraphRequest
from app.projects.service import ProjectService

from .dispatch import Job, _run, apply_proposal, recover
from .harnesses import ACCOUNT_MODELS
from .local import Blocked, validate_pair
from .routing import RoutingTrace
from .workflow import ready


class Target(Contract):
    path: RepoPath
    symbol: str
    test: RepoPath


class HarnessCommand(IndexGraphRequest):
    action: Literal["options", "run", "review", "approve", "reject", "repository", "recover", "output"]
    expected_version: Positive
    harness: Harness
    target: Target | None = None
    attempt_id: UUID | None = None
    preview_hash: str | None = None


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
    progress: str | None = None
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


def execute(db, project, task_id, command: HarnessCommand, background=None) -> HarnessResult:
    board = ProjectService(db).board(project, command.snapshot_id, command.ref, command.commit_sha)
    task = next((item for item in board.tasks if item.id == task_id), None)
    if not task or task.version != command.expected_version or task.harness != command.harness:
        raise Blocked("Task version or harness changed. Refresh the board.")
    scope = IndexGraphRequest(snapshot_id=command.snapshot_id, ref=command.ref, commit_sha=command.commit_sha)
    if command.action == "repository":
        from .repository import start
        return HarnessResult(task=start(db, task, scope, background))
    if command.action == "output":
        if task.execution_state == "running":
            from .repository import progress_for
            return HarnessResult(task=task, progress=progress_for(project, task.id))
        with db.read(project) as repos:
            attempts = [a for a in repos.attempts.for_task(task.id) if a.snapshot_id == scope.snapshot_id
                        and a.provider == "codex-repository" and a.state == "completed"]
            if not attempts:
                return HarnessResult(task=task)
            latest = max(attempts, key=lambda a: (a.created_at, a.id))
            output = repos.local_outputs.get(latest.id)
            snapshot = repos.snapshots.get(output.snapshot_id) if output else None
        if not snapshot:
            raise Blocked("The reviewed output is unavailable.")
        return HarnessResult(task=task, branch=snapshot.ref, commit=snapshot.commit_sha,
                             verification="Branch tests passed." if task.stage == "optimize"
                             and task.execution_state == "completed" else "Branch verification pending.")
    if command.action == "recover":
        with db.read(project) as repos:
            active = next((a for a in repos.attempts.for_task(task.id) if a.snapshot_id == scope.snapshot_id
                           and a.provider == "codex-repository" and a.state in ("queued", "running")), None)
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
            raise Blocked("Check local Git, Docker and the node:22-bookworm test image.") from None
        with db.read(project) as repos:
            return HarnessResult(task=repos.tasks.get(task_id))

    with db.read(project) as repos:
        attempt = next((a for a in repos.attempts.for_task(task_id)
                        if a.state == "paused" and a.snapshot_id == scope.snapshot_id), None)
        saved = repos.local_proposals.get(attempt.id) if attempt else None
    if not saved or task.execution_state != "paused":
        raise Blocked("No checked proposal for this task and snapshot.")
    if command.action == "review":
        details = {}
        apply_proposal(db, project, attempt.id, lambda _: False, expected=task,
                       inspect=lambda preview, test: details.update(
                           patch=preview.patch, test=test, skills=getattr(preview, "skills", ()),
                           tests=getattr(preview, "tests", ()), commands=getattr(preview, "commands", ()),
                           repairs=getattr(preview, "repairs", 0),
                           session_turns=getattr(preview, "session_turns", 0),
                           source_reads=getattr(preview, "source_reads", 0),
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
            verify(db, project, attempt.id)
            verification = "Branch tests passed."
        except Exception:
            verification = "Branch verification pending. Check the test suite before integration."
    with db.read(project) as repos:
        return HarnessResult(task=repos.tasks.get(task_id), branch=result.branch_ref, commit=result.commit_sha,
                             verification=verification)
