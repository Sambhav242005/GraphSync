"""Explicit, bounded board dispatch. No automatic plan creation or publication."""

from concurrent.futures import ThreadPoolExecutor
import logging
from threading import Event, Thread
from time import time
from typing import Literal
from uuid import UUID

from app.contracts.domain import Contract
from app.db import WriteConflict
from app.knowledge.graph_types import IndexGraphRequest
from app.projects.service import ProjectService
from app.scheduler import Scheduler, SchedulerError

from . import control, repository
from .access import pending_problem
from .local import Blocked

log = logging.getLogger(__name__)


class QueueCommand(IndexGraphRequest):
    action: Literal["inspect", "schedule", "clear"]
    all_branches: bool
    run_id: UUID | None = None
    expected: str | None = None


class QueueItem(Contract):
    id: UUID
    title: str
    ref: str
    status: Literal["available", "waiting", "running", "recovering", "blocked", "scheduled", "question"]
    reason: str | None = None


class QueueView(Contract):
    items: tuple[QueueItem, ...]
    revision: str


def _view(repos, command):
    items, versions = [], []
    queue = {entry.task_id: entry for entry in repos.workers.queue()}
    for task in sorted(repos.tasks.list(), key=lambda t: str(t.id)):
        if (not task.run_id or task.harness != "codex" or
                (not command.all_branches and task.target_ref != command.ref) or
                (command.run_id and task.run_id != command.run_id)):
            continue
        entry = queue.get(task.id)
        reason = None
        if task.execution_state == "running":
            status = "running" if control.status(task.project_id, task.id) != "absent" else "recovering"
        elif task.execution_state == "paused" and task.blocker == repository.AWAITING:
            status = "question"
        elif task.execution_state in ("ready", "queued") and task.stage in ("identify", "build", "optimize"):
            if entry:
                reason = entry.reason or ("Approval expired." if entry.expires <= time() else None)
                status = "blocked" if reason else "waiting" if task.execution_state == "queued" else "scheduled"
            else:
                status = "available"
        else:
            continue
        items.append(QueueItem(id=task.id, title=task.title, ref=task.target_ref, status=status, reason=reason))
        versions.append((str(task.id), task.version, str(entry.ticket) if entry else None))
    return QueueView(items=tuple(items), revision=repository.digest((repos.projects.get().policy_version, versions)))


def manage(db, project, command):
    ProjectService(db).board(project, command.snapshot_id, command.ref, command.commit_sha)
    if command.action == "inspect":
        with db.read(project) as repos:
            return _view(repos, command)
    with db.transaction(project) as repos:
        view = _view(repos, command)
        if command.expected != view.revision:
            raise Blocked("The task list changed. Review the current queue before continuing.")
        selected = [item for item in view.items if item.status == "available"]
        if command.action == "schedule" and not 1 <= len(selected) <= 50:
            raise Blocked("Choose a run with 1 to 50 available Codex tasks.")
        for item in view.items:
            if command.action == "schedule" and item.status == "available":
                repository._policy(repos, repos.tasks.get(item.id))
                repos.workers.enqueue(item.id)
            elif command.action == "clear" and item.status in ("scheduled", "blocked", "waiting"):
                repos.workers.discard(item.id)
            else:
                continue
            repos.events.append("task.changed", dict(task_id=str(item.id), action=command.action), ref=item.ref)
        return _view(repos, command)


class WorkerPool:
    def __init__(self, db):
        self.db = db
        self.stop = Event()
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="codex-worker")
        self.jobs = {}
        self.thread = Thread(target=self._loop, name="graphsync-dispatch", daemon=True)

    def start(self):
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread.is_alive():
            self.thread.join()
        self.executor.shutdown(wait=True)

    def _loop(self):
        while not self.stop.is_set():
            try:
                self.tick()
            except Exception:
                log.warning("Worker queue unavailable. Will retry.")
            self.stop.wait(2)

    def tick(self):
        for key, future in list(self.jobs.items()):
            if future.done():
                del self.jobs[key]
                if future.exception():
                    log.warning("Local dispatch failed for task %s", key[1])
        for repo in ProjectService(self.db).projects():
            if self.stop.is_set() or len(self.jobs) >= 2:
                return
            with self.db.read(repo.id) as repos:
                if not repos.workers.has_work():
                    continue
                queue = repos.workers.queue()
                tasks = {t.id: t for t in repos.tasks.list()}
                for task in tasks.values():
                    key = repo.id, task.id
                    if task.execution_state == "paused" and task.blocker == repository.AWAITING:
                        paused = next((a for a in repos.attempts.for_task(task.id)
                                       if a.state == "paused" and a.provider == repository.PROVIDER), None)
                        if paused and (problem := pending_problem(repos, paused.id, time())):
                            try:
                                Scheduler(self.db).record_attempt(repo.id, task.id, paused.id, "failed",
                                    expected_version=task.version, reason=problem)
                            except WriteConflict:
                                pass  # An operator already answered or dismissed this question.
                        continue
                    if (task.execution_state != "running" or key in self.jobs or
                            control.status(*key) != "absent"):
                        continue
                    active = next((a for a in repos.attempts.for_task(task.id)
                                   if a.state == "running" and a.provider == repository.PROVIDER), None)
                    saved = repos.workers.load(active.id) if active else None
                    if not saved:
                        continue
                    pin = repos.snapshots.get(active.snapshot_id)
                    scope = IndexGraphRequest(snapshot_id=pin.id, ref=pin.ref, commit_sha=pin.commit_sha)
                    self.jobs[key] = self.executor.submit(repository.work, self.db, task, scope, active,
                                                          repo.repo_root, saved["policy"], restoring=True)
                    if len(self.jobs) >= 2:
                        return
                if not queue or repos.workers.occupied() >= 2:
                    continue
            # A managed target must integrate a checked change before another scheduled
            # writer starts there. Independent feature refs may work in parallel.
            busy = {t.target_ref for t in tasks.values()
                    if (t.target_ref == repo.integration_ref and t.target_ref.startswith("refs/heads/factory/integration/") and
                     (t.execution_state == "running" or
                      t.blocker in ("Checked proposal awaiting local review", repository.AWAITING) or
                      t.stage == "test" or (t.stage == "optimize" and t.execution_state == "completed")))}
            for entry in queue:
                if self.stop.is_set() or len(self.jobs) >= 2:
                    return
                task = tasks.get(entry.task_id)
                key = repo.id, entry.task_id
                if (entry.reason or entry.expires <= time() or not task or task.execution_state != "ready"
                        or key in self.jobs or task.target_ref in busy):
                    continue
                self.jobs[key] = self.executor.submit(self._dispatch, repo.id, task, entry)
                if task.target_ref == repo.integration_ref and task.target_ref.startswith("refs/heads/factory/integration/"):
                    busy.add(task.target_ref)

    def _dispatch(self, project, task, entry):
        try:
            snapshot = next((s for s in ProjectService(self.db).branches(project).snapshots
                             if s.ref == task.target_ref), None)
            if not snapshot:
                raise Blocked("The approved branch is unavailable.")
            scope = IndexGraphRequest(snapshot_id=snapshot.id, ref=snapshot.ref, commit_sha=snapshot.commit_sha)
            repository.start(self.db, task, scope, None, ticket=entry.ticket)
            return
        except SchedulerError as error:
            if error.code in ("workers_busy", "ticket_changed"):
                return
            reason = "Task is no longer eligible. Review its dependencies and attempt budget."
        except Blocked as error:
            reason = str(error)
        except WriteConflict:
            return
        except Exception:
            reason = "Check project, branch and worker availability."
        with self.db.transaction(project) as repos:
            repos.workers.block(entry, reason)
