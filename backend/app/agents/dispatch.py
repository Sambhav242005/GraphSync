"""Bounded local dispatch. The model never controls the scheduler or publication."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import PurePosixPath
from uuid import UUID

from app.capabilities.read_source import ReadSourceArgs
from app.contracts.domain import ExecutionState as State
from app.db import Database
from app.db.records import LocalProposal
from app.knowledge.edit_branch import GraphEditBranchService, GraphEditCommitRequest
from app.knowledge.graph import GraphService
from app.knowledge.source_edit import GraphSourceService
from app.projects.service import ProjectService, _committed_snapshot
from app.scheduler import Scheduler

from .harnesses import ACCOUNT_MODELS, ADAPTERS
from .local import MODELS, Blocked, validate_pair
from .workflow import generate, ready, show_patch

PROVIDERS = {f"{name}-local-review": name for name in ADAPTERS}
PROVIDERS["codex-repository"] = "codex"
PROVIDERS.update({f"{name}-account": name for name in ACCOUNT_MODELS})


@dataclass(frozen=True)
class Job:
    task: UUID
    path: str
    symbol: str
    test: str


@contextmanager
def _exclusive(db: Database, task: UUID):
    """A process crash releases this lock. Never break a live worker's reservation."""
    root = db.path.resolve().parent / "dispatch-locks"
    root.mkdir(mode=0o700, exist_ok=True)
    with (root / str(task)).open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Blocked("Another local worker owns this task") from None
        yield


def _run(db, project, job, model, repair, *, expected=None):
    scheduler = Scheduler(db)
    previous = None
    with _exclusive(db, job.task):
        for number in range(2 if repair else 1):
            task, scope = ready(db, project, job.task)
            if expected and expected != (task, scope):
                raise Blocked("Task or branch changed. Refresh the board.")
            model = ACCOUNT_MODELS.get(task.harness, model)
            provider = f"{task.harness}-account" if task.harness in ACCOUNT_MODELS else "ollama-local-review"
            if not {job.path, job.test}.issubset(task.planned_paths):
                raise Blocked("Unplanned input")
            ProjectService(db).board(project, scope.snapshot_id, scope.ref, scope.commit_sha)
            reserved, attempt = scheduler.reserve_attempt(
                project, task.id, scope.snapshot_id, expected_version=task.version,
                provider=provider, model=model)
            running = scheduler.record_attempt(project, task.id, attempt.id, State.RUNNING,
                                               expected_version=reserved.version)
            try:
                draft, preview, result, summary = generate(
                    db, running, scope, job.path, job.symbol, job.test, model, attempt_id=attempt.id, repair=previous)
                if result["exit_code"] == 0:
                    proposal = LocalProposal(
                        project_id=project, task_id=task.id, attempt_id=attempt.id, snapshot_id=scope.snapshot_id,
                        evidence_id=UUID(summary["evidence_id"]), source_id=draft.evidence_id,
                        content_hash=draft.expected_content_hash, replacement=draft.replacement,
                        test_path=job.test, preview_hash=preview.preview_hash)
                    with db.transaction(project) as repos:
                        if repos.tasks.get(task.id) != running or repos.attempts.get(attempt.id).state != State.RUNNING:
                            raise Blocked("Attempt is no longer active")
                        repos.local_proposals.add(proposal)
            except BaseException as error:
                reason = str(error) if isinstance(error, Blocked) else "Local proposal generation stopped"
                scheduler.record_attempt(project, task.id, attempt.id, State.FAILED,
                                         expected_version=running.version, reason=reason)
                raise
            if result["exit_code"] == 0:
                scheduler.record_attempt(project, task.id, attempt.id, State.PAUSED, expected_version=running.version,
                                         reason="Checked proposal awaiting local review")
                return {"task": str(task.id), "harness": task.harness, "attempt": str(attempt.id), "state": "paused",
                        "preview_hash": preview.preview_hash, "evidence": summary["evidence_id"]}
            failed = scheduler.record_attempt(project, task.id, attempt.id, State.FAILED,
                                              expected_version=running.version, reason="Isolated proposal check failed")
            if number or not repair or result["exit_code"] != 1:
                raise Blocked("Isolated proposal check failed")
            # Only ordinary test failures qualify. A new attempt consumes another scheduler budget slot.
            scheduler.retry(project, task.id, expected_version=failed.version)
            previous = draft.replacement


def dispatch(db: Database, project: UUID, jobs: list[Job], model: str, *, repair=False) -> list[dict]:
    if not 1 <= len(jobs) <= 2 or len({job.task for job in jobs}) != len(jobs):
        raise Blocked("Select one or two distinct tasks")
    if model not in MODELS:
        raise Blocked("Unsupported local model")
    for job in jobs:
        source, test = PurePosixPath(job.path), PurePosixPath(job.test)
        validate_pair(source.name, test.name)
        if source.parent != test.parent or not job.symbol.strip():
            raise Blocked("Select a definition and sibling test")
        for path in (job.path, job.test):
            ReadSourceArgs(path=path)

    def execute(job):
        try:
            return _run(db, project, job, model, repair)
        except Exception as error:
            # Keep failures independent. Never print exception data that may contain source or provider responses.
            reason = str(error) if isinstance(error, Blocked) else getattr(error, "code", type(error).__name__)
            return {"task": str(job.task), "error": reason}

    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(execute, jobs))


def history(db, project):
    with db.read(project) as repos:
        candidates = {}
        for link in repos.local_candidates.list():
            candidate = repos.merge_candidates.get(link.candidate_id)
            candidates.setdefault(link.attempt_id, []).append({"id": str(candidate.id), "state": candidate.state})
        for attempt in repos.attempts.list():
            if attempt.provider in PROVIDERS:
                entry = repos.local_proposals.get(attempt.id)
                output = repos.local_outputs.get(attempt.id)
                source = repos.snapshots.get(output.snapshot_id) if output else None
                yield {"attempt": str(attempt.id), "task": str(attempt.task_id), "state": attempt.state,
                       "harness": PROVIDERS[attempt.provider], "model": attempt.model, "snapshot": str(attempt.snapshot_id),
                       "preview_hash": entry.preview_hash if entry else None, "branch": source.ref if source else None,
                       "commit": source.commit_sha if source else None,
                       "candidates": candidates.get(attempt.id, [])}


def _owned(repos, attempt_id):
    attempt = repos.attempts.get(attempt_id)
    if not attempt or attempt.provider not in PROVIDERS:
        raise Blocked("Unknown local attempt")
    return attempt


def recover(db, project, attempt_id, *, reject=False, expected=None):
    """Reconcile a stopped dispatcher without rerunning a model, check or Git write."""
    with db.read(project) as repos:
        task_id = _owned(repos, attempt_id).task_id
    with _exclusive(db, task_id):
        with db.read(project) as repos:
            attempt = _owned(repos, attempt_id)
            task = repos.tasks.get(task_id)
            saved = repos.local_proposals.get(attempt_id)
        if expected and task != expected:
            raise Blocked("Task changed during review")
        if reject and attempt.state == State.PAUSED:
            state, reason = State.FAILED, "Operator rejected local proposal"
        elif not reject and attempt.state in (State.QUEUED, State.RUNNING):
            state, reason = ((State.PAUSED, "Checked proposal awaiting local review") if saved else
                             (State.FAILED, "Local dispatcher interrupted before saving a proposal"))
        else:
            raise Blocked("No interrupted attempt or pending review for this action")
        return Scheduler(db).record_attempt(project, task_id, attempt_id, state,
                                            expected_version=task.version, reason=reason)


def apply_proposal(db, project, attempt_id, confirm, *, inspect=None, expected=None):
    with db.read(project) as repos:
        task_id = _owned(repos, attempt_id).task_id
    with _exclusive(db, task_id):
        with db.read(project) as repos:
            attempt = _owned(repos, attempt_id)
            saved = repos.local_proposals.get(attempt_id)
            task = repos.tasks.get(task_id)
            run = repos.runs.get(attempt.run_id)
            scope = repos.snapshots.get(attempt.snapshot_id)
            if expected and task != expected:
                raise Blocked("Task changed during review")
            if (not saved or task.execution_state != State.PAUSED or attempt.state != State.PAUSED
                    or run.state not in (State.RUNNING, State.READY) or task.target_ref != scope.ref):
                raise Blocked("Attempt is not awaiting review")
            evidence = repos.evidence.get(saved.evidence_id)
            note = repos.notes.get(scope.id, evidence.source_id)
            if not note or note.attempt_id != attempt.id or note.evidence_id != evidence.id:
                raise Blocked("Missing check evidence")
            report = json.loads(note.content)
        if attempt.provider == "codex-repository":
            from .repository import prepare
            preview, publish = prepare(db, task, scope, saved, report)
            description = (f"{len(preview.commands)} project checks passed" if preview.commands else
                           f"{len(preview.tests)} test files passed" if preview.tests else "Static checks only")
        else:
            graph = GraphService(db, ProjectService(db))
            request = GraphEditCommitRequest(snapshot_id=scope.id, ref=scope.ref, commit_sha=scope.commit_sha,
                                             evidence_id=saved.source_id, expected_content_hash=saved.content_hash,
                                             replacement=saved.replacement, expected_preview_hash=saved.preview_hash,
                                             approve=True)
            prepared = GraphSourceService(db, graph).prepare_edit(project, request)
            preview = prepared.preview
            if (not preview.syntax.valid or preview.preview_hash != saved.preview_hash
                    or report["preview_hash"] != saved.preview_hash or report["check"]["exit_code"] != 0
                    or report["check"]["source_sha256"] != sha256(prepared.updated).hexdigest()
                    or not {preview.path, saved.test_path}.issubset(task.planned_paths)):
                raise Blocked("Proposal no longer matches checked input")
            description = saved.test_path

            def publish():
                return GraphEditBranchService(db, graph).commit(project, request)

        if inspect:
            inspect(preview, description)
        else:
            print(json.dumps({"task": str(task_id), "ref": scope.ref, "commit": scope.commit_sha,
                              "test": description, "check": report.get("check", report.get("checks"))}))
            show_patch(preview)
        if not confirm(preview.preview_hash):
            return None
        with db.read(project) as repos:
            if repos.tasks.get(task_id) != task or repos.runs.get(run.id) != run:
                raise Blocked("Task or run changed during review")
        result = publish()
        output = _committed_snapshot(project, result.branch_ref, result.commit_sha)
        with db.transaction(project) as repos:
            if repos.snapshots.get(output.id) is None:
                repos.snapshots.add(output)
        Scheduler(db).record_attempt(project, task_id, attempt.id, State.COMPLETED, expected_version=task.version,
                                     output_snapshot_id=output.id)
        return result
