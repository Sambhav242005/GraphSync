"""Reconcile interrupted single-process board work. Never replay a provider or Git write."""

import logging

from app.contracts.domain import IntegrationState as Integration
from app.projects.service import ProjectService
from app.scheduler import SchedulerError

from . import control
from .dispatch import _exclusive, recover
from .local import Blocked
from .release import _load, _queue, _transition
from .repository import PROVIDER

log = logging.getLogger(__name__)


def _publication(db, project, attempt):
    with _exclusive(db, attempt.task_id):
        repo, task, source, _ = _load(db, project, attempt.id)
        if task.integration_state != Integration.VERIFIED:
            return
        with db.read(project) as repos:
            link = repos.local_candidates.latest(attempt.id)
            candidate = repos.merge_candidates.get(link.candidate_id) if link else None
        if not candidate or candidate.source_snapshot_id != source.id or not candidate.approval_id:
            return
        if candidate.state == "publishing":
            candidate, = _queue(db, repo).reconcile(candidate.id)
        if candidate.state == "published":
            _transition(db, task, candidate, Integration.MERGED)
        elif candidate.state == "stale":
            _transition(db, task, candidate, Integration.BLOCKED, candidate.reason)


def reconcile(db):
    for repo in ProjectService(db).projects():
        with db.read(repo.id) as repos:
            tasks = {t.id: t for t in repos.tasks.list()}
            attempts = repos.attempts.list()
        for attempt in attempts:
            task = tasks.get(attempt.task_id)
            if not task or attempt.provider != PROVIDER:
                continue
            try:
                if attempt.state in ("queued", "running") and control.status(repo.id, task.id) == "absent":
                    with db.read(repo.id) as repos:
                        if (attempt.state == "running" and repos.workers.load(attempt.id)
                                and not repos.local_proposals.get(attempt.id)):
                            continue  # Resume under the worker lock after startup.
                    recover(db, repo.id, attempt.id, expected=task)
                elif attempt.state == "completed" and task.integration_state == Integration.VERIFIED:
                    _publication(db, repo.id, attempt)
            except (Blocked, SchedulerError, OSError, ValueError):
                # A live process may have the lock, or the checkout may be offline.
                log.warning("Deferred local recovery for attempt %s", attempt.id)
