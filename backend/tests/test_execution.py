"""Offline verification of the execution runtime.

Every provider, workspace, command and merge effect is injected. No real Codex CLI,
host shell or destructive Git operation is used in these tests.
"""

from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4, uuid5

from app.api.execution_api import router as execution_router
from app.capabilities import CapabilityGateway
from app.capabilities.read_source import READ_SOURCE
from app.contracts.domain import ExecutionState, IntegrationState, Project, Snapshot, Stage, Task
from app.contracts.ports import (
    Assignment,
    CapabilityManifest,
    ContextManifest,
    DeliveryReceipt,
    SessionEvent,
    SessionRef,
    Usage,
    VerificationResult,
)
from app.db import Attempt, Database, Policy, Ref, Run, WriteConflict
from app.db.merge_candidates import MergeCandidate
from app.db.workspaces import Worktree
from app.execution import (
    CodexAdapter,
    Dispatcher,
    ExecutionDenied,
    ExecutionService,
    IsolatedTestRunner,
    LocalWorkerTransport,
    MergeGate,
    safe_environment,
)
from app.execution.adapter import EXECUTABLES
from app.execution.runner import CHECK_REGISTRY
from app.execution.transport import (
    CancellationToken,
    DatabaseWorktreeResolver,
    ProbeResult,
    TransportResult,
    validate_argv,
)
from app.execution.types import (
    CheckExecution,
    CheckRequest,
    DispatchRequest,
    MergeApprovalRequest,
    MergeDecisionRequest,
    ProviderCapabilities,
    RepairRequest,
)
from app.scheduler import Scheduler, SchedulerError

NOW = datetime(2026, 11, 30, tzinfo=timezone.utc)
MAIN = "refs/heads/main"
BASE = "1" * 40
SHA_A = "a" * 40
SHA_B = "b" * 40
SHA_C = "d" * 40


class FakeWorkspace:
    """Deterministic worktree allocation without invoking Git."""

    def __init__(self, database: Database, project_id: UUID, root: Path) -> None:
        self.database = database
        self.project_id = project_id
        self.root = root
        self.by_worktree: dict[UUID, Snapshot] = {}
        self.provisioned: list[Snapshot] = []
        self.reconciled = 0

    def provision(self, *, run_id, task_id, attempt_id, base_sha, adoption=None) -> Snapshot:
        worktree_id = uuid4()
        ref = f"refs/heads/factory/{run_id}/{task_id}/{attempt_id}"
        snapshot = Snapshot(
            id=uuid5(worktree_id, f"{base_sha}:0:None"), project_id=self.project_id,
            ref=ref, commit_sha=base_sha, worktree_id=worktree_id, state="ready",
        )
        path = self.root / str(worktree_id)
        path.mkdir(parents=True, exist_ok=True)
        with self.database.transaction(self.project_id) as repos:
            repos.workspaces.add(Worktree(
                id=worktree_id, project_id=self.project_id, run_id=run_id, task_id=task_id,
                attempt_id=attempt_id, ref=ref, path=str(path), base_sha=base_sha,
                head_sha=base_sha, state="active",
            ))
            repos.snapshots.add(snapshot)
        self.by_worktree[worktree_id] = snapshot
        self.provisioned.append(snapshot)
        return snapshot

    def reconcile(self) -> dict[UUID, Snapshot | None]:
        self.reconciled += 1
        return dict(self.by_worktree)


class FakeWorkerTransport:
    def __init__(
        self, *, output: bytes = b'{"usage":{"input_tokens":12,"output_tokens":7},"model":"fixture"}\n',
        state: str = "exited", exit_code: int = 0, probe_output: bytes = b"codex 1.2.3",
        probe_exit: int = 0, cancel_on_run: bool = False,
    ) -> None:
        self.output = output
        self.state = state
        self.exit_code = exit_code
        self.probe_output = probe_output
        self.probe_exit = probe_exit
        self.cancel_on_run = cancel_on_run
        self.calls: list[dict] = []
        self.token: CancellationToken | None = None

    def run(self, *, argv, cwd, environment, timeout_seconds, input_data, cancellation):
        self.calls.append({
            "argv": argv, "cwd": cwd, "environment": dict(environment),
            "timeout": timeout_seconds, "input": input_data,
        })
        self.token = cancellation
        if self.cancel_on_run:
            cancellation.cancel()
        state = "canceled" if cancellation.cancelled() else self.state
        return TransportResult(state, self.exit_code, self.output, b"", 25)

    def probe(self, *, argv, cwd, environment, timeout_seconds):
        self.calls.append({"argv": argv, "environment": dict(environment)})
        return ProbeResult(self.probe_exit, self.probe_output, 3)


class FakeCommandTransport:
    def __init__(self, *, output: bytes = b"all tests passed\n", exit_code: int = 0, state: str = "exited") -> None:
        self.output = output
        self.exit_code = exit_code
        self.state = state
        self.calls: list[dict] = []

    def run(self, *, argv, cwd, environment, timeout_seconds, input_data, cancellation):
        from app.execution.runner import CommandOutcome
        self.calls.append({"argv": argv, "cwd": cwd, "environment": dict(environment), "timeout": timeout_seconds})
        return CommandOutcome(self.state, self.exit_code, self.output, 17)


class StubAdapter:
    """A worker that stays running until explicitly canceled."""

    def __init__(self) -> None:
        self.canceled: list[SessionRef] = []
        self.capabilities = ProviderCapabilities(provider="codex", probed_at=NOW, reason="fixture")

    def probe(self) -> ProviderCapabilities:
        return self.capabilities

    def start(self, assignment: Assignment, context: ContextManifest, grant: CapabilityManifest) -> SessionRef:
        return SessionRef(provider="codex", session_id=f"session-{context.identity.attempt_id}",
                          attempt_id=context.identity.attempt_id)

    def events(self, session: SessionRef):
        return iter((SessionEvent(kind="started", timestamp=NOW),))

    def cancel(self, session: SessionRef) -> None:
        self.canceled.append(session)

    def deliver_context(self, session, context) -> DeliveryReceipt:
        return DeliveryReceipt(state="unsupported", reason="fixture")

    def refresh_capabilities(self, session, grant) -> DeliveryReceipt:
        return DeliveryReceipt(state="unsupported", reason="fixture")


class UnknownObserver:
    def observe(self, session):
        return "unknown"


class FakeMerge:
    def __init__(self, database: Database, project_id: UUID) -> None:
        self.database = database
        self.project_id = project_id
        self.candidates: dict[UUID, MergeCandidate] = {}

    def _save(self, candidate: MergeCandidate) -> MergeCandidate:
        with self.database.transaction(self.project_id) as repos:
            previous = repos.merge_candidates.get(candidate.id)
            if previous is None:
                repos.merge_candidates.add(candidate)
            else:
                repos.merge_candidates.update(candidate, candidate.version - 1)
        self.candidates[candidate.id] = candidate
        return candidate

    def prepare(self, source_snapshot_id, expected_target_sha) -> MergeCandidate:
        candidate = MergeCandidate(
            id=uuid4(), project_id=self.project_id, source_snapshot_id=source_snapshot_id,
            source_sha=BASE, target_ref=MAIN, expected_target_sha=expected_target_sha,
            candidate_sha=SHA_C, candidate_snapshot_id=uuid4(), state="checking",
        )
        with self.database.transaction(self.project_id) as repos:
            repos.snapshots.add(Snapshot(
                id=candidate.candidate_snapshot_id, project_id=self.project_id,
                ref=MAIN, commit_sha=SHA_C, state="ready",
            ))
        return self._save(candidate)

    def record_checks(self, candidate_id, expected_version, report: VerificationResult) -> MergeCandidate:
        previous = self.candidates[candidate_id]
        passed = all(check.state == "exited" and check.exit_code == 0 for check in report.checks)
        return self._save(previous.model_copy(update={
            "state": "verified" if passed else "blocked", "checks": report,
            "reason": None if passed else "fixture checks failed", "version": expected_version + 1,
        }))

    def approve(self, approval, expected_version) -> MergeCandidate:
        previous = self.candidates[approval.candidate_id]
        return self._save(previous.model_copy(update={"state": "approved", "approval_id": approval.id,
                                                       "version": expected_version + 1}))

    def publish(self, candidate_id, expected_version) -> MergeCandidate:
        previous = self.candidates[candidate_id]
        return self._save(previous.model_copy(update={"state": "published", "version": expected_version + 1}))


class ExecutionTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = Database(self.root / "factory.sqlite3")
        self.database.migrate()
        self.project_id, self.run_id = uuid4(), uuid4()
        self.task_a, self.task_b, self.task_c = uuid4(), uuid4(), uuid4()
        self.scheduler = Scheduler(self.database)
        self.managed = self.root / "managed"
        self.workspace = FakeWorkspace(self.database, self.project_id, self.managed)
        self.resolver = DatabaseWorktreeResolver(
            self.database, self.project_id, managed_root=self.managed,
        )
        rule = {
            "effect": "allow", "capability_id": READ_SOURCE.id, "roles": ["coder"],
            "providers": ["local"],
            "tasks": [str(self.task_a), str(self.task_b), str(self.task_c)], "paths": ["src"],
        }
        with self.database.transaction(self.project_id) as repos:
            repos.projects.add(Project(
                id=self.project_id, repo_root=str(self.root / "repo"), integration_ref=MAIN,
                goal="execution tests", policy_version=1,
            ))
            repos.runs.add(Run(
                id=self.run_id, project_id=self.project_id, state=ExecutionState.READY,
                budgets={"max_attempts": 3}, created_at=NOW,
            ))
            repos.policies.add(Policy(
                project_id=self.project_id, version=1, rules=(rule,), approval_id=uuid4(), created_at=NOW,
            ))
            repos.refs.observe(Ref(
                project_id=self.project_id, full_ref=MAIN, observed_head_sha=BASE,
                state="active", observed_at=NOW,
            ))
        tasks = (
            Task(id=self.task_a, project_id=self.project_id, run_id=self.run_id, title="Build A",
                 acceptance=("A passes",), target_ref=MAIN, planned_paths=("src",)),
            Task(id=self.task_b, project_id=self.project_id, run_id=self.run_id, title="Build B",
                 acceptance=("B passes",), target_ref=MAIN, planned_paths=("src",)),
            Task(id=self.task_c, project_id=self.project_id, run_id=self.run_id, title="Build C",
                 acceptance=("C passes",), target_ref=MAIN, planned_paths=("src",)),
        )
        self.registered = self.scheduler.register(self.project_id, tasks)
        self.gateway = CapabilityGateway(self.database, clock=lambda: NOW)
        self.merge = FakeMerge(self.database, self.project_id)
        self.gate = MergeGate(self.database, self.scheduler, self.merge, clock=lambda: NOW)

    def build_runtime(self, transport=None, command=None, adapter=None, observer=None):
        transport = transport or FakeWorkerTransport()
        adapter = adapter or CodexAdapter(
            transport, worktree_path=self.resolver, clock=lambda: NOW,
        )
        runner = IsolatedTestRunner(
            self.database, command or FakeCommandTransport(), self.resolver, clock=lambda: NOW,
        )
        dispatcher = Dispatcher(
            self.database, self.scheduler, self.workspace, self.gateway, adapter, self.resolver,
            observer=observer, provider="codex", clock=lambda: NOW,
        )
        service = ExecutionService(self.database, self.scheduler, dispatcher, runner, self.gate)
        return adapter, runner, dispatcher, service

    def dispatch_request(self, task_id, version, *, base_sha=BASE, paths=("src",)):
        return DispatchRequest(
            task_id=task_id, expected_version=version, base_sha=base_sha, ref=MAIN,
            role="coder", allowed_paths=paths, timeout_seconds=30,
        )

    def check_request(self, task_id, snapshot_id, commit_sha, *, check_id="python-unittest"):
        return CheckRequest(
            task_id=task_id, check_id=check_id, expected_snapshot_id=snapshot_id,
            expected_commit_sha=commit_sha, timeout_seconds=30,
        )

    def task(self, task_id):
        with self.database.read(self.project_id) as repos:
            return repos.tasks.get(task_id)

    def usage_rows(self, attempt_id):
        with self.database.read(self.project_id) as repos:
            return repos.usage.for_attempt(attempt_id)

    def test_denied_unauthorized_argv_bounded_environment_and_allowlist(self):
        with self.assertRaises(ExecutionDenied) as denied:
            LocalWorkerTransport().run(
                argv=("codex", "exec", "; rm -rf /"), cwd=self.root,
                environment=safe_environment(), timeout_seconds=5,
                input_data=None, cancellation=CancellationToken(),
            )
        self.assertEqual(denied.exception.code, "argv_denied")
        with self.assertRaises(ExecutionDenied):
            validate_argv(("cmd.exe", "/c", "whoami"), EXECUTABLES)
        with self.assertRaises(ExecutionDenied):
            validate_argv(("codex", "exec", "$(touch /tmp/x)"), EXECUTABLES)

        transport = FakeWorkerTransport()
        adapter = CodexAdapter(transport, worktree_path=self.resolver, clock=lambda: NOW)
        task = self.task(self.task_a)
        request = self.dispatch_request(self.task_a, task.version)
        decision = Dispatcher(
            self.database, self.scheduler, self.workspace, self.gateway, adapter, self.resolver,
            clock=lambda: NOW,
        ).dispatch(self.project_id, request)
        self.assertEqual(decision.capability_ids, (READ_SOURCE.id,))
        argv = [call["argv"] for call in transport.calls if "argv" in call][-1]
        self.assertIn("exec", argv)
        self.assertNotIn(";", "".join(argv))
        self.assertEqual(argv[-1], "-")
        self.assertEqual(set(CHECK_REGISTRY) & {"python-unittest", "node-typecheck"},
                         {"python-unittest", "node-typecheck"})

        with patch.dict(os.environ, {
            "GRAPHSYNC_API_TOKEN": "token-fixture", "AWS_SECRET_ACCESS_KEY": "secret-fixture",
        }):
            environment = safe_environment()
        self.assertNotIn("GRAPHSYNC_API_TOKEN", environment)
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", environment)
        self.assertNotIn("secret-fixture", str(environment))
        self.assertEqual(environment["GIT_TERMINAL_PROMPT"], "0")

    def test_unknown_usage_is_reported_truthfully_and_provider_counts_are_exact(self):
        unknown = FakeWorkerTransport(output=b"no structured usage here\n")
        adapter, _, dispatcher, service = self.build_runtime(transport=unknown)
        task = self.task(self.task_a)
        decision = dispatcher.dispatch(self.project_id, self.dispatch_request(self.task_a, task.version))
        rows = self.usage_rows(decision.attempt_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].count_source, "unknown")
        self.assertIsNone(rows[0].input_tokens)
        self.assertIsNone(rows[0].output_tokens)
        self.assertIsNone(rows[0].cached_input_tokens)
        self.assertEqual(rows[0].duration_ms, 25)

        reported = FakeWorkerTransport(output=b'{"usage":{"input_tokens":12,"output_tokens":7},"model":"fixture"}\n')
        reported_adapter, _, reported_dispatcher, _ = self.build_runtime(transport=reported)
        task = self.task(self.task_b)
        decision = reported_dispatcher.dispatch(
            self.project_id, self.dispatch_request(self.task_b, task.version),
        )
        rows = self.usage_rows(decision.attempt_id)
        self.assertEqual(rows[0].count_source, "provider")
        self.assertEqual((rows[0].input_tokens, rows[0].output_tokens), (12, 7))
        self.assertEqual(rows[0].model, "fixture")
        self.assertEqual(decision.capabilities.usage_count_source, "unknown")
        self.assertEqual(decision.capabilities.supports_session_resume, "unknown")

    def test_cancellation_is_explicit_and_reconciliation_keeps_unknown_state(self):
        adapter, _, dispatcher, _ = self.build_runtime(transport=FakeWorkerTransport(cancel_on_run=True))
        task = self.task(self.task_a)
        decision = dispatcher.dispatch(self.project_id, self.dispatch_request(self.task_a, task.version))
        canceled = self.task(self.task_a)
        self.assertEqual(canceled.execution_state, ExecutionState.CANCELED)
        self.assertEqual(decision.session_id, f"codex-{decision.attempt_id}")
        events = list(adapter.events(SessionRef(
            provider="codex", session_id=decision.session_id, attempt_id=decision.attempt_id,
        )))
        self.assertEqual(events[-1].kind, "canceled")

        stub = StubAdapter()
        unknown_dispatcher = self.build_runtime(
            adapter=StubAdapter(), observer=UnknownObserver(),
        )[2]
        running = self.build_runtime(adapter=stub)[2]
        task = self.task(self.task_b)
        running_decision = running.dispatch(
            self.project_id, self.dispatch_request(self.task_b, task.version),
        )
        with self.database.read(self.project_id) as repos:
            attempt = repos.attempts.get(running_decision.attempt_id)
        self.assertEqual(attempt.state, ExecutionState.RUNNING)

        cancel_task = self.task(self.task_c)
        cancel_decision = running.dispatch(
            self.project_id, self.dispatch_request(self.task_c, cancel_task.version),
        )
        updated = running.cancel(self.project_id, self.task_c, self.task(self.task_c).version)
        self.assertEqual(updated.execution_state, ExecutionState.CANCELED)
        self.assertEqual(len(stub.canceled), 1)
        self.assertIn(cancel_decision.attempt_id, [item.attempt_id for item in stub.canceled])

        with self.database.transaction(self.project_id) as repos:
            prior = repos.attempts.get(running_decision.attempt_id)
            repos.attempts.update(prior.model_copy(update={"state": ExecutionState.PAUSED}))
        reconciled = unknown_dispatcher.reconcile(self.project_id)
        blocked = [item for item in reconciled if item.id == self.task_b]
        self.assertEqual(blocked[0].execution_state, ExecutionState.BLOCKED)
        self.assertEqual(self.workspace.reconciled, 1)

    def test_two_concurrent_tasks_keep_distinct_branches_sessions_and_grants(self):
        adapter, _, dispatcher, service = self.build_runtime()
        tasks = {self.task_a: self.task(self.task_a), self.task_b: self.task(self.task_b)}

        def launch(task_id):
            return dispatcher.dispatch(
                self.project_id, self.dispatch_request(task_id, tasks[task_id].version),
            )

        with ThreadPoolExecutor(max_workers=2) as workers:
            decisions = dict(zip((self.task_a, self.task_b), workers.map(launch, (self.task_a, self.task_b))))

        self.assertEqual(len({item.snapshot_id for item in decisions.values()}), 2)
        self.assertEqual(len({item.session_id for item in decisions.values()}), 2)
        self.assertEqual(len({item.attempt_id for item in decisions.values()}), 2)
        refs = {item.id: item.ref for item in self.workspace.provisioned}
        self.assertEqual({refs[item.snapshot_id] for item in decisions.values()},
                         {self.workspace.provisioned[0].ref, self.workspace.provisioned[1].ref})
        with self.database.read(self.project_id) as repos:
            grants = [repos.grants.for_attempt(item.attempt_id) for item in decisions.values()]
        self.assertEqual([grant[0].capability_ids for grant in grants],
                         [(READ_SOURCE.id,), (READ_SOURCE.id,)])
        self.assertNotEqual(grants[0][0].identity.attempt_id, grants[1][0].identity.attempt_id)
        status = service.status(self.project_id)
        self.assertEqual(len(status.tasks), 3)
        self.assertTrue(all(item.last_verification_passed is None for item in status.tasks))

        with self.assertRaises(WriteConflict):
            dispatcher.dispatch(self.project_id, self.dispatch_request(self.task_a, tasks[self.task_a].version))

    def test_failed_check_creates_repair_attempt_and_evidence_is_retained(self):
        command = FakeCommandTransport(
            output=b"FAILED test_execution::one\nAssertionError: fixture\n", exit_code=1,
        )
        adapter, runner, dispatcher, service = self.build_runtime(command=command)
        task = self.task(self.task_a)
        decision = dispatcher.dispatch(self.project_id, self.dispatch_request(self.task_a, task.version))
        executed = runner.run(
            self.project_id, self.check_request(self.task_a, decision.snapshot_id, decision.commit_sha),
        )
        self.assertEqual(executed.result.exit_code, 1)
        self.assertEqual(executed.output_sha256, sha256(command.output).hexdigest())
        self.assertEqual(executed.output_bytes, len(command.output))
        with self.database.read(self.project_id) as repos:
            evidence = repos.evidence.for_snapshot(decision.snapshot_id)
            events = [event for event in repos.events.after() if event.kind == "verification.completed"]
        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0].content_hash, executed.output_sha256)
        self.assertEqual(evidence[0].source_id, decision.attempt_id)
        retained = b64decode(events[-1].payload["raw_b64"])
        self.assertEqual(retained, command.output)
        self.assertIn("AssertionError", retained.decode())

        recorded = service.checks(self.project_id, self.task_a)
        self.assertEqual(len(recorded), 1)
        failed = service.record_checks(
            self.project_id, self.task_a, recorded, expected_version=self.task(self.task_a).version,
        )
        self.assertEqual((failed.stage, failed.execution_state), (Stage.BUILD, ExecutionState.FAILED))
        repair = self.gate.repair(self.project_id, self.task_a, RepairRequest(
            expected_version=failed.version, reason="checks_failed",
        ).reason)
        self.assertEqual(repair.state, ExecutionState.READY)
        self.assertEqual(repair.attempt_number, 2)
        again = dispatcher.dispatch(
            self.project_id, self.dispatch_request(self.task_a, self.task(self.task_a).version),
        )
        self.assertNotEqual(again.attempt_id, decision.attempt_id)
        with self.database.read(self.project_id) as repos:
            self.assertEqual(len(repos.evidence.for_snapshot(decision.snapshot_id)), 1)

    def test_stale_target_sha_is_rejected_before_merge(self):
        command = FakeCommandTransport(output=b"ok\n", exit_code=0)
        _, runner, dispatcher, service = self.build_runtime(command=command)
        task = self.task(self.task_a)
        decision = dispatcher.dispatch(self.project_id, self.dispatch_request(self.task_a, task.version))
        runner.run(self.project_id, self.check_request(self.task_a, decision.snapshot_id, decision.commit_sha))
        recorded = service.checks(self.project_id, self.task_a)
        service.record_checks(
            self.project_id, self.task_a, recorded, expected_version=self.task(self.task_a).version,
        )
        with self.assertRaises(ExecutionDenied) as stale:
            self.gate.prepare(
                self.project_id, self.task_a, decision.snapshot_id, "f" * 40,
                expected_version=self.task(self.task_a).version,
            )
        self.assertEqual(stale.exception.code, "stale_target_sha")
        candidate = self.gate.prepare(
            self.project_id, self.task_a, decision.snapshot_id, BASE,
            expected_version=self.task(self.task_a).version,
        )
        passing = VerificationResult(
            snapshot_id=candidate.candidate_snapshot_id,
            checks=(CheckExecution(
                task_id=self.task_a, check_id="python-unittest",
                result=recorded[0].result, snapshot_id=candidate.candidate_snapshot_id,
                ref=MAIN, commit_sha=SHA_C, worktree_id=decision.snapshot_id,
                output_sha256=recorded[0].output_sha256, output_bytes=recorded[0].output_bytes,
                truncated=False, output_preview="ok",
            ).result,),
        )
        verified = self.gate.record_checks(
            self.project_id, self.task_a, candidate.id, candidate.version, passing,
        )
        self.assertEqual(verified.state, "verified")
        request = MergeDecisionRequest(
            expected_version=verified.version, action="approve",
            approval=MergeApprovalRequest(
                id=uuid4(), source_sha=BASE, candidate_sha=SHA_C,
            ),
            expected_target_sha=BASE,
        )
        approved = self.gate.decide(self.project_id, candidate.id, request)
        self.assertEqual(approved.state, "approved")
        with self.database.transaction(self.project_id) as repos:
            repos.refs.observe(Ref(
                project_id=self.project_id, full_ref=MAIN, observed_head_sha=SHA_B,
                state="active", observed_at=NOW + timedelta(seconds=1),
            ))
        with self.assertRaises(ExecutionDenied) as moved:
            self.gate.decide(
                self.project_id, candidate.id,
                request.model_copy(update={"expected_version": verified.version + 1}),
            )
        self.assertEqual(moved.exception.code, "stale_target_sha")
        self.assertEqual(self.task(self.task_a).integration_state, IntegrationState.VERIFIED)

    def test_api_router_requires_the_existing_bearer_dependency(self):
        paths = {route.path for route in execution_router.routes}
        self.assertIn("/api/v1/execution/{project_id}/status", paths)
        self.assertIn("/api/v1/execution/{project_id}/dispatch", paths)
        self.assertIn("/api/v1/execution/{project_id}/candidates/{candidate_id}/decide", paths)
        self.assertTrue(execution_router.dependencies)


if __name__ == "__main__":
    unittest.main()
