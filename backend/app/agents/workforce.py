"""Operator read model for the latest scoped Codex attempts, including recovery."""

from hashlib import sha256
import json
from time import time
from uuid import UUID

from app.contracts.domain import Contract, Nonnegative, Snapshot, UtcTimestamp
from app.db.contexts import Receipt
from app.knowledge.decisions import clean
from app.projects.service import ProjectService

from . import control
from .access import GrantInfo, _info, pending_problem
from .repository import AWAITING, PROVIDER, digest, progress_for
from .routing import RoutingTrace


class Worker(Contract):
    task_id: UUID
    attempt_id: UUID
    title: str
    version: int
    phase: str
    progress: str | None
    session: str | None
    model: str | None
    resumes: Nonnegative
    started_at: UtcTimestamp
    finished_at: UtcTimestamp | None
    receipts: tuple[Receipt, ...]
    access: GrantInfo | None
    routing: tuple[RoutingTrace, ...]
    provider_tokens: Nonnegative | None
    question: str | None
    question_blocker: str | None


class Workforce(Contract):
    scope: Snapshot
    workers: tuple[Worker, ...]
    truncated: bool


def _report(repos, attempt):
    proposal = repos.local_proposals.get(attempt.id)
    if not proposal:
        return {}
    evidence = repos.evidence.get(proposal.evidence_id)
    if not evidence or evidence.kind != "log" or evidence.snapshot_id != attempt.snapshot_id:
        return {}
    note = repos.notes.get(attempt.snapshot_id, evidence.source_id)
    if not note or note.evidence_id != evidence.id or note.attempt_id != attempt.id:
        return {}
    try:
        body = json.loads(note.content)
    except (ValueError, UnicodeError):
        return {}
    if not isinstance(body, dict) or digest(body) != proposal.preview_hash or body.get("attempt") != str(attempt.id):
        return {}
    return body


def _describe(repos, attempt):
    task = repos.tasks.get(attempt.task_id)
    saved = repos.workers.load(attempt.id) or {}
    report = _report(repos, attempt)
    receipts = repos.contexts.for_attempt(attempt.id)
    grants = [g for g in repos.grants.for_attempt(attempt.id) if "repository" in g.argument_constraints]
    access = _info(repos, grants[0]) if len(grants) == 1 else None
    phase, question, problem = str(attempt.state), None, None
    latest = repos.attempts.latest(task.id)
    progress = task.blocker if latest and latest.id == attempt.id else None
    if attempt.state == "running":
        state = control.status(attempt.project_id, task.id)
        if state == "absent":
            phase = "recovering" if saved else "interrupted"
        else:
            phase = "stopping" if state == "stopping" else "running"
            progress = progress_for(attempt.project_id, task.id)
    elif (attempt.state == "paused" and task.blocker == AWAITING and saved.get("question")
          and saved["version"] == task.version):
        phase = "question"
        question = clean(saved["question"])[:800]
        problem = pending_problem(repos, attempt.id, time())
        if not access or access.status != "active":
            problem = problem or "The worker permission changed. Dismiss this question and retry."
    elif attempt.state == "paused" and report:
        phase = "review"
    thread = attempt.session_id or saved.get("thread")
    confirmed = next((r for r in receipts if r.accepted_at), None)
    model = confirmed.model if confirmed else None
    tokens = report.get("coding_tokens") if report else saved.get("tokens")
    if tokens is None and confirmed:
        tokens = confirmed.provider_tokens
    return Worker(task_id=task.id, attempt_id=attempt.id, version=task.version, title=clean(task.title)[:240],
                  phase=phase, progress=clean(progress)[:400] if progress else None, started_at=attempt.created_at,
                  finished_at=attempt.finished_at, receipts=receipts, question=question, question_blocker=problem,
                  access=access, routing=(report or saved).get("routing", []), provider_tokens=tokens, model=model,
                  session=sha256(thread.encode()).hexdigest()[:12] if thread else None,
                  resumes=(report or saved).get("resumes", 0))


def workforce(db, project, command):
    projects = ProjectService(db)
    scope = projects.board(project, command.snapshot_id, command.ref, command.commit_sha).scope
    with db.read(project) as repos:
        attempts = repos.attempts.recent(scope.id, PROVIDER)
        workers = tuple(_describe(repos, attempt) for attempt in attempts[:100])
        return Workforce(scope=scope, workers=workers, truncated=len(attempts) > 100)
