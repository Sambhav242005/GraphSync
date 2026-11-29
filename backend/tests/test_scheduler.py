"""Offline verification of the durable task scheduler."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from app.contracts.domain import ExecutionState as Execution, IntegrationState as Integration, Project, Snapshot
from app.contracts.domain import Stage, Task
from app.contracts.ports import CommandResult, VerificationResult
from app.db import Database, Run, WriteConflict
from app.scheduler import Scheduler, SchedulerError, register_tasks

MAIN = "refs/heads/main"
FEATURE = "refs/heads/factory/worker"


class SchedulerTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "factory.sqlite3"
        self.database = Database(self.path)
        self.database.migrate()
        self.scheduler = Scheduler(self.database)
        self.project = uuid4()
        self.run = Run(
            id=uuid4(), project_id=self.project, state=Execution.READY, budgets={"max_attempts": 2},
            created_at=datetime.now(timezone.utc),
        )
        self.snapshot = Snapshot(
            id=uuid4(), project_id=self.project, ref=FEATURE, commit_sha="a" * 40, worktree_id=uuid4(),
        )
        with self.database.transaction(self.project) as repos:
            repos.projects.add(Project(
                id=self.project, repo_root=temporary.name, integration_ref=MAIN, goal="Build", policy_version=1,
            ))
            repos.runs.add(self.run)
            repos.snapshots.add(self.snapshot)

    def task(self, **changes):
        return Task.model_validate({
            "id": uuid4(), "project_id": self.project, "run_id": self.run.id, "title": "Build feature",
            "acceptance": ("Checks pass",), "target_ref": MAIN, **changes,
        })

    def persisted(self, task_id):
        with self.database.read(self.project) as repos:
            return repos.tasks.get(task_id)

    def observe(self, task, attempt, state, **fields):
        return self.scheduler.record_attempt(
            self.project, task.id, attempt.id, state, expected_version=task.version, **fields,
        )

    def reserve(self, task):
        return self.scheduler.reserve_attempt(
            self.project, task.id, self.snapshot.id, expected_version=task.version,
        )

    def build(self, task):
        task, attempt = self.reserve(task)
        task = self.observe(task, attempt, Execution.RUNNING, provider="fixture", session_id="session-1")
        return self.observe(task, attempt, Execution.COMPLETED)

    def verify(self, task, *, snapshot=None, exit_code=0):
        report = VerificationResult(
            snapshot_id=snapshot or self.snapshot.id,
            checks=(CommandResult(state="exited", exit_code=exit_code, artifact_ids=(uuid4(),)),),
        )
        return self.scheduler.record_verification(self.project, task.id, report, expected_version=task.version)

    def test_rejects_invalid_edges_before_mutating_task_or_outbox(self):
        first, second = self.task(), self.task()
        first = first.model_copy(update={"dependency_ids": (second.id,)})
        second = second.model_copy(update={"dependency_ids": (first.id,)})
        for invalid, message in (
            ((first, second), "cycle"),
            ((self.task(dependency_ids=(uuid4(),)),), "Unknown dependency"),
            ((first.model_copy(update={"dependency_ids": (second.id, second.id)}), second), "unique"),
        ):
            with self.assertRaisesRegex(SchedulerError, message):
                self.scheduler.register(self.project, invalid)
        with self.database.read(self.project) as repos:
            self.assertEqual(repos.tasks.list(), [])
            self.assertEqual(repos.events.after(), [])

        first = first.model_copy(update={"dependency_ids": ()})
        lead, follower = self.scheduler.register(self.project, [first, second])
        with self.assertRaisesRegex(SchedulerError, "cycle"):
            self.scheduler.replace_dependencies(self.project, lead.id, (follower.id,), expected_version=lead.version)
        with self.assertRaises(WriteConflict):
            self.scheduler.replace_dependencies(self.project, lead.id, (), expected_version=1)
        self.assertEqual(self.persisted(lead.id), lead)

    def test_draft_stays_queued_and_transaction_rolls_back_registration(self):
        draft = self.task(run_id=None)
        registered, = self.scheduler.register(self.project, [draft])
        self.assertEqual(registered.execution_state, Execution.QUEUED)
        self.assertEqual(self.scheduler.ready(self.project), ())
        with self.assertRaisesRegex(RuntimeError, "roll back"):
            with self.database.transaction(self.project) as repos:
                register_tasks(repos, [self.task()])
                raise RuntimeError("roll back")
        with self.database.read(self.project) as repos:
            self.assertEqual(repos.tasks.list(), [registered])
            sequence = [event.seq for event in repos.events.after()]
        self.scheduler.refresh(self.project)
        with self.database.read(self.project) as repos:
            self.assertEqual([event.seq for event in repos.events.after()], sequence)

    def test_branch_completion_and_candidate_verification_do_not_unlock_dependency(self):
        first = self.task()
        second = self.task(dependency_ids=(first.id,))
        waiting, first = self.scheduler.register(self.project, [second, first])
        self.assertEqual(self.scheduler.ready(self.project, run_id=self.run.id), (first,))
        self.assertEqual(waiting.execution_state, Execution.QUEUED)

        first = self.verify(self.build(first))
        self.assertEqual((first.stage, first.execution_state, first.integration_state),
                         (Stage.OPTIMIZE, Execution.COMPLETED, Integration.PENDING))
        with self.assertRaisesRegex(SchedulerError, "Cannot change integration"):
            self.scheduler.record_integration(
                self.project, first.id, Integration.MERGED, uuid4(), expected_version=first.version,
            )
        candidate = uuid4()
        for state in (Integration.PROPOSED, Integration.CHECKING, Integration.VERIFIED):
            first = self.scheduler.record_integration(
                self.project, first.id, state, candidate, expected_version=first.version,
            )
            self.assertEqual(self.scheduler.ready(self.project), ())
        first = self.scheduler.record_integration(
            self.project, first.id, Integration.MERGED, candidate, expected_version=first.version,
        )
        self.assertEqual(first.stage, Stage.DONE)
        self.assertEqual(self.scheduler.ready(self.project), (self.persisted(waiting.id),))
        with self.database.read(self.project) as repos:
            events = repos.events.after(limit=100)
            self.assertEqual(events[-2].payload["integration_state"], "merged")
            self.assertEqual(events[-1].payload["execution_state"], "ready")
            self.assertTrue(any(event.kind == "verification.completed" for event in events))

    def test_failed_test_requires_repair_and_attempt_budget_survives_reopen(self):
        task, = self.scheduler.register(self.project, [self.task()])
        task = self.verify(self.build(task), exit_code=1)
        self.assertEqual((task.stage, task.execution_state), (Stage.BUILD, Execution.FAILED))
        self.assertEqual(self.scheduler.ready(self.project), ())
        self.database = Database(self.path)
        self.scheduler = Scheduler(self.database)
        task = self.scheduler.retry(self.project, task.id, expected_version=task.version)
        task, attempt = self.reserve(task)
        task = self.observe(task, attempt, Execution.FAILED, reason="Adapter startup failed")
        with self.assertRaisesRegex(SchedulerError, "All 2 attempts") as raised:
            self.scheduler.retry(self.project, task.id, expected_version=task.version)
        self.assertEqual(raised.exception.code, "retry_budget_exhausted")
        with self.database.read(self.project) as repos:
            attempts = repos.attempts.for_task(task.id)
            self.assertCountEqual([entry.state for entry in attempts], [Execution.COMPLETED, Execution.FAILED])

    def test_claim_is_atomic_and_unknown_attempt_is_reconciled_only_by_observation(self):
        task, = self.scheduler.register(self.project, [self.task()])

        def reserve(_):
            try:
                return self.reserve(task)
            except WriteConflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as threads:
            claimed, = [result for result in threads.map(reserve, range(2)) if result is not None]
        task, attempt = claimed
        self.scheduler = Scheduler(Database(self.path))
        self.assertEqual(self.scheduler.ready(self.project), ())
        with self.assertRaisesRegex(SchedulerError, "already has a reserved"):
            self.reserve(task)
        task = self.observe(task, attempt, "unknown", reason="Controller exited during dispatch")
        self.assertEqual(task.execution_state, Execution.BLOCKED)
        with self.assertRaisesRegex(SchedulerError, "confirm its state"):
            self.scheduler.control(self.project, task.id, "cancel", expected_version=task.version)
        self.assertEqual(self.scheduler.ready(self.project), ())
        task = self.observe(task, attempt, Execution.RUNNING, provider="fixture", session_id="recovered")
        task = self.observe(task, attempt, Execution.PAUSED)
        self.assertEqual(task.execution_state, Execution.PAUSED)
        task = self.observe(task, attempt, Execution.RUNNING)
        task = self.observe(task, attempt, Execution.CANCELED)
        self.assertEqual(task.execution_state, Execution.CANCELED)
        with self.database.read(self.project) as repos:
            self.assertIsNotNone(repos.attempts.get(attempt.id).finished_at)

    def test_rejects_empty_or_foreign_checks_and_rechecks_optimization(self):
        task, = self.scheduler.register(self.project, [self.task()])
        task = self.build(task)
        with self.assertRaisesRegex(SchedulerError, "check result"):
            self.scheduler.record_verification(
                self.project, task.id, VerificationResult(snapshot_id=self.snapshot.id, checks=()),
                expected_version=task.version,
            )
        other = Snapshot(id=uuid4(), project_id=self.project, ref=MAIN, commit_sha="b" * 40)
        with self.database.transaction(self.project) as repos:
            repos.snapshots.add(other)
        with self.assertRaisesRegex(SchedulerError, "attempt's ref and worktree"):
            self.verify(task, snapshot=other.id)
        task = self.verify(task)
        task = self.scheduler.request_optimization(self.project, task.id, expected_version=task.version)
        task = self.build(task)
        self.assertEqual(task.stage, Stage.TEST)
        with self.assertRaisesRegex(SchedulerError, "verified branch-local"):
            self.scheduler.record_integration(
                self.project, task.id, Integration.PROPOSED, uuid4(), expected_version=task.version,
            )
        self.assertEqual(self.verify(task).stage, Stage.OPTIMIZE)

    def test_inactive_run_and_paused_optimization_are_not_dispatchable(self):
        inactive = Run(
            id=uuid4(), project_id=self.project, state=Execution.QUEUED, created_at=datetime.now(timezone.utc),
        )
        with self.database.transaction(self.project) as repos:
            repos.runs.add(inactive)
        active, draft = self.scheduler.register(self.project, [self.task(), self.task(run_id=inactive.id)])
        self.assertEqual(draft.execution_state, Execution.QUEUED)
        self.assertEqual(self.scheduler.ready(self.project), (active,))
        active = self.verify(self.build(active))
        active = self.scheduler.request_optimization(self.project, active.id, expected_version=active.version)
        paused = self.scheduler.control(self.project, active.id, "pause", expected_version=active.version)
        self.assertEqual(self.scheduler.ready(self.project), ())
        owner = uuid4()
        assigned = self.scheduler.control(
            self.project, paused.id, "reassign", expected_version=paused.version, owner_id=owner,
        )
        resumed = self.scheduler.control(self.project, assigned.id, "resume", expected_version=assigned.version)
        self.assertEqual((resumed.stage, resumed.owner_id), (Stage.OPTIMIZE, owner))
        self.assertEqual(self.scheduler.ready(self.project), (resumed,))
