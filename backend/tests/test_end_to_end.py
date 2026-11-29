"""Evidence-backed backend walkthrough: registration through merge publication.

All workers and model calls are injected offline adapters. No Codex process, hosted
provider or network call is made. The clarification step is an explicitly labeled
simulation because T38's inbox and approval service are not present in this branch.
"""

import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import UUID, uuid4, uuid5

from app.capabilities import CapabilityGateway, GatewayDenied
from app.capabilities.skills import SkillService
from app.contracts.domain import ExecutionState as Execution, IntegrationState as Integration, Snapshot, Stage
from app.contracts.ports import (
    AttemptIdentity, CommandResult, Selection, TaskContext, ToolRequest, VerificationResult,
)
from app.db import Attempt, Database, Policy
from app.knowledge.ask_service import KnowledgeService
from app.knowledge.ask_types import AskRequest
from app.knowledge.graph import GraphService
from app.knowledge.graph_types import IndexGraphRequest
from app.knowledge.history import HistoryService
from app.knowledge.intake import KnowledgeIntake
from app.knowledge.types import KnowledgeSubmission
from app.main import app
from app.projects.service import ProjectService
from app.scheduler import Scheduler
from app.workspace.merge import MergeApproval, MergeQueue
from app.workspace.service import BranchAdoption, WorkspaceService

from test_history_ask import FakeProvider

PROJECTS = "/api/v1/projects"
TOKEN = "offline-e2e-token"
INTEGRATION = "refs/heads/factory/integration/e2e"
WORKER = "refs/heads/factory/e2e/worker"
SOURCE = "def helper():\n    return 42\n\ndef login():\n    return helper()\n"
WORKER_SOURCE = SOURCE + "\ndef make_token(code: str) -> str:\n    return '-'.join(code.strip().lower().split())\n"
TEST_SOURCE = """import unittest

from auth import login, make_token


class AuthTest(unittest.TestCase):
    def test_login(self):
        self.assertEqual(login(), 42)

    def test_token(self):
        self.assertEqual(make_token('  AB-12 '), 'ab-12')
"""


def git(cwd: Path, *args: str) -> str:
    """Run trusted local Git with a clean environment; fail the test on error."""
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    result = subprocess.run(
        ["git", "-c", "user.name=GraphSync E2E", "-c", "user.email=e2e@example.invalid",
         "-c", "core.autocrlf=false", "-C", str(cwd), *args],
        text=True, capture_output=True, env=environment, timeout=30, check=False,
    )
    if result.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


class EndToEndWalkthroughTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        self.managed = root / "managed"
        self.db_path = root / "app" / "state.sqlite3"
        settings = patch.dict(os.environ, {"GRAPHSYNC_API_TOKEN": TOKEN, "GRAPHSYNC_DB_PATH": str(self.db_path)})
        settings.start()
        self.addCleanup(settings.stop)
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        self.addAsyncCleanup(lifespan.__aexit__, None, None, None)

        git(self.repo, "init", "--initial-branch=main")
        (self.repo / "auth.py").write_text(SOURCE, encoding="utf-8", newline="\n")
        (self.repo / "tests").mkdir()
        (self.repo / "tests" / "test_auth.py").write_text(TEST_SOURCE, encoding="utf-8", newline="\n")
        git(self.repo, "add", "--all")
        git(self.repo, "commit", "-m", "Initial auth fixture")
        self.base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "branch", INTEGRATION.removeprefix("refs/heads/"))
        git(self.repo, "branch", WORKER.removeprefix("refs/heads/"))
        self.database = Database(self.db_path)

    async def request(self, method, path, *, body=None, query=None, token=TOKEN, key=None):
        headers = []
        if token is not None:
            headers.append((b"authorization", f"Bearer {token}".encode()))
        if body is not None:
            headers.append((b"content-type", b"application/json"))
        if key is not None:
            headers.append((b"idempotency-key", key.encode()))
        sent = []

        async def receive():
            return {"type": "http.request", "body": json.dumps(body).encode() if body is not None else b""}

        async def send(message):
            sent.append(message)

        await app({
            "type": "http", "method": method, "path": path, "headers": headers,
            "query_string": urlencode(query or {}).encode(), "scheme": "http",
            "http_version": "1.1", "client": ("127.0.0.1", 4567), "server": ("127.0.0.1", 8000),
        }, receive, send)
        payload = b"".join(message.get("body", b"") for message in sent[1:])
        return sent[0]["status"], json.loads(payload)

    def check(self, worktree: Path) -> CommandResult:
        """Run the same configured check against an injected worker checkout."""
        result = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-p", "test_auth.py"],
            cwd=str(worktree), text=True, capture_output=True, timeout=30, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return CommandResult(state="exited", exit_code=result.returncode)

    async def test_project_plan_dispatch_knowledge_clarification_and_merge_walkthrough(self):
        # 1. Project registration through the authenticated ASGI API.
        status, project = await self.request("POST", PROJECTS, body={
            "repo_root": str(self.repo), "integration_ref": INTEGRATION,
            "goal": "Walk one bounded auth task through the factory.",
        })
        self.assertEqual(status, 201, project)
        project_key = project["id"]
        project_id = UUID(project_key)
        path = f"{PROJECTS}/{project_key}"
        status, inventory = await self.request("GET", f"{path}/branches")
        self.assertEqual(status, 200, inventory)
        worker_snapshot = next(item for item in inventory["snapshots"] if item["ref"] == WORKER)

        # 2. Plan approval and run creation with two independent tasks.
        unrelated_id, lead_id = str(uuid4()), str(uuid4())
        draft = {
            "requirements": "Expose a deterministic token normalizer and prove the check passes.",
            "max_attempts": 2,
            "tasks": [
                {"id": lead_id, "title": "Add make_token", "acceptance": ["Auth checks pass"],
                 "target_ref": WORKER, "planned_paths": ["auth.py"]},
                {"id": unrelated_id, "title": "Unrelated documentation review",
                 "acceptance": ["No code change needed"], "target_ref": INTEGRATION,
                 "planned_paths": ["tests"]},
            ],
        }
        status, plan = await self.request("POST", f"{path}/plans", body=draft)
        self.assertEqual(status, 201, plan)
        status, approved = await self.request(
            "POST", f"{path}/plans/{plan['id']}/approve", body={"expected_version": plan["version"]},
        )
        self.assertEqual(status, 200, approved)
        status, started = await self.request("POST", f"{path}/runs", key="e2e-once", body={
            "plan_id": plan["id"], "expected_version": approved["version"],
        })
        self.assertEqual(status, 201, started)
        lead = next(task for task in started["tasks"] if task["id"] == lead_id)
        unrelated = next(task for task in started["tasks"] if task["id"] == unrelated_id)
        self.assertEqual((lead["stage"], lead["execution_state"], lead["integration_state"]),
                         ("identify", "ready", "pending"))

        # 3. Dispatch: the injected dispatcher reserves an attempt, provisions an approved
        #    existing branch worktree and observes the worker. No real Codex process exists here.
        self.assertEqual(worker_snapshot["ref"], WORKER)
        scheduler = Scheduler(self.database)
        attempt_id = uuid4()
        workspace = WorkspaceService(self.database, project_id, self.managed)
        provisioned = workspace.provision(
            run_id=UUID(started["run"]["id"]), task_id=UUID(lead_id), attempt_id=attempt_id,
            base_sha=self.base, adoption=BranchAdoption(WORKER, self.base, uuid4()),
        )
        self.assertIsNotNone(provisioned.worktree_id)
        with self.database.read(project_id) as repos:
            worktree = Path(repos.workspaces.get(provisioned.worktree_id).path)
        attempt = Attempt(
            id=attempt_id, project_id=project_id, task_id=UUID(lead_id),
            run_id=UUID(started["run"]["id"]), snapshot_id=provisioned.id,
            worktree_id=provisioned.worktree_id, state=Execution.QUEUED,
            created_at=datetime.now(timezone.utc),
        )
        with self.database.transaction(project_id) as repos:
            repos.attempts.add(attempt)
        running = scheduler.record_attempt(
            project_id, UUID(lead_id), attempt_id, Execution.RUNNING,
            expected_version=lead["version"], provider="local", session_id="offline-e2e-session",
        )

        # 4. Minimal capability grant: read-source allowed, shell unavailable.
        gateway = CapabilityGateway(self.database)
        policy = Policy(
            project_id=project_id, version=2, created_at=datetime.now(timezone.utc), approval_id=uuid4(),
            rules=({
                "effect": "allow", "capability_id": "read-source", "roles": ["frontend"],
                "providers": ["local"], "refs": [WORKER], "tasks": [lead_id], "paths": ["auth.py"],
            },),
        )
        with self.database.transaction(project_id) as repos:
            repos.policies.add(policy)
            repos.projects.activate_policy(2, expected_version=1)
        identity = AttemptIdentity(
            project_id=project_id, task_id=UUID(lead_id), attempt_id=attempt_id,
            snapshot_id=provisioned.id,
        )
        context = TaskContext(identity=identity, role="frontend", summary="Untrusted task text",
                              allowed_paths=("auth.py",))
        grant = gateway.issue(Selection(capability_ids=("read-source",), reason_code="offline-fixture"), context)
        self.assertEqual(grant.grant.allowed_paths, ("auth.py",))
        invocation = gateway.invoke(project_id, grant.credential.get_secret_value(), ToolRequest(
            request_id=uuid4(), grant_id=grant.grant.id, capability_id="read-source",
            arguments={"path": "auth.py"},
        ))
        self.assertTrue(invocation.authorization.allowed)
        self.assertEqual(invocation.result.commit_sha, provisioned.commit_sha)
        with self.assertRaises(GatewayDenied) as denied:
            gateway.issue(Selection(capability_ids=("shell",), reason_code="offline-fixture"), context)
        self.assertEqual(denied.exception.reason_code, "capability_unavailable")

        # 5. Injected worker edits and commits in its own worktree; the human checkout is untouched.
        (worktree / "auth.py").write_text(WORKER_SOURCE, encoding="utf-8", newline="\n")
        workspace.reserve(provisioned.worktree_id, attempt_id, "auth.py")
        git(worktree, "add", "auth.py")
        git(worktree, "commit", "-m", "Add make_token")
        worker_sha = git(worktree, "rev-parse", "HEAD")
        committed = workspace.refresh(provisioned.worktree_id)
        self.assertIsNone(committed.overlay_hash)
        self.assertEqual(committed.commit_sha, worker_sha)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.base)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

        # 6. Clarification is SIMULATED: a structured log note is a real intake record, but
        #    T38's dedup/cooldown/inbox/approved-answer service does not exist in this branch.
        intake = KnowledgeIntake(self.database, project_id)
        question = '{"error":"check failed","question":"Which normalization is authoritative?"}'
        question_result = intake.ingest(KnowledgeSubmission(
            snapshot_id=provisioned.id, ref=WORKER, kind="log", content=question,
            task_id=UUID(lead_id), attempt_id=attempt_id, source_key="clarify-normalization",
        ))
        self.assertTrue(question_result.created)
        duplicate = intake.ingest(KnowledgeSubmission(
            snapshot_id=provisioned.id, ref=WORKER, kind="log", content=question,
            task_id=UUID(lead_id), attempt_id=attempt_id, source_key="clarify-normalization",
        ))
        self.assertFalse(duplicate.created)
        blocked = scheduler.record_attempt(
            project_id, UUID(lead_id), attempt_id, "unknown",
            expected_version=running.version, reason="Clarification required: confirm normalization",
        )
        self.assertEqual(blocked.execution_state, Execution.BLOCKED)
        with self.database.read(project_id) as repos:
            self.assertEqual(repos.tasks.get(UUID(unrelated_id)).execution_state, Execution.READY)
        answer = intake.ingest(KnowledgeSubmission(
            snapshot_id=committed.id, ref=WORKER, kind="decision",
            content="Human answer: lowercase and collapse whitespace.", task_id=UUID(lead_id),
            source_key="clarify-normalization-answer",
        ))
        with self.database.read(project_id) as repos:
            self.assertEqual(repos.notes.get(committed.id, answer.original.id).text(),
                             "Human answer: lowercase and collapse whitespace.")
            self.assertEqual(repos.notes.get(committed.id, answer.original.id).status, "proposed")
        recovered = scheduler.record_attempt(
            project_id, UUID(lead_id), attempt_id, Execution.RUNNING, expected_version=blocked.version,
        )
        completed = scheduler.record_attempt(
            project_id, UUID(lead_id), attempt_id, Execution.COMPLETED, expected_version=recovered.version,
        )
        self.assertEqual((completed.stage, completed.execution_state), (Stage.TEST, Execution.READY))

        # 7. Check evidence is recorded from real subprocess results, never synthesized.
        unit = self.check(worktree)
        diff_check = subprocess.run(
            ["git", "-C", str(self.repo), "diff", "--check", self.base, worker_sha],
            text=True, capture_output=True, timeout=30, check=False,
        )
        self.assertEqual(diff_check.returncode, 0, diff_check.stderr)
        verified = scheduler.record_verification(
            project_id, UUID(lead_id), VerificationResult(
                snapshot_id=committed.id,
                checks=(unit, CommandResult(state="exited", exit_code=diff_check.returncode)),
            ), expected_version=completed.version,
        )
        self.assertEqual((verified.stage, verified.execution_state), (Stage.OPTIMIZE, Execution.COMPLETED))
        with self.database.read(project_id) as repos:
            check_events = [event for event in repos.events.after(limit=200)
                            if event.kind == "verification.completed"]
            self.assertTrue(check_events)
            self.assertEqual(check_events[-1].payload["passed"], True)
            self.assertEqual(len(check_events[-1].payload["checks"]), 2)

        # 8. Graph, facts and Ask use the exact committed worker revision and offline provider.
        #    The graph API binds to the deterministic branch/commit snapshot, not a worktree id.
        graph_snapshot = Snapshot(
            id=uuid5(project_id, f"{WORKER}\0{worker_sha}"), project_id=project_id,
            ref=WORKER, commit_sha=worker_sha, state="ready",
        )
        with self.database.transaction(project_id) as repos:
            if repos.snapshots.get(graph_snapshot.id) is None:
                repos.snapshots.add(graph_snapshot)
        projects = ProjectService(self.database)
        graph = GraphService(self.database, projects)
        scope = IndexGraphRequest(snapshot_id=graph_snapshot.id, ref=WORKER, commit_sha=worker_sha)
        view = graph.index(project_id, scope)
        self.assertTrue(any(node.kind == "definition" and node.name == "make_token" for node in view.nodes))
        with self.database.read(project_id) as repos:
            structural = [record for record in repos.graph.for_snapshot(graph_snapshot.id)
                          if record.predicate == "structure.node"]
            self.assertGreater(len(structural), 0)
        provider = FakeProvider()
        history = HistoryService(self.database, projects, provider_factory=lambda: provider)
        history.map(project_id, WORKER, worker_sha, refresh=True)
        knowledge = KnowledgeService(
            self.database, graph, SkillService(self.database, projects), history,
            provider_factory=lambda: provider,
        )
        response = knowledge.ask(project_id, AskRequest(
            **scope.model_dump(), question="Which function normalizes auth tokens?",
        ))
        self.assertEqual((response.scope.id, response.scope.commit_sha), (graph_snapshot.id, worker_sha))
        self.assertEqual(response.mode, "routed")
        self.assertTrue(response.evidence)
        self.assertTrue(any(step.kind == "model" for step in response.trace))

        # 9. Merge preview and exact gating, then publication to the factory-owned ref.
        queue = MergeQueue(self.database, project_id, self.managed, owned_integration_ref=INTEGRATION)
        candidate = queue.prepare(committed.id, self.base)
        self.assertEqual(candidate.state, "checking")
        self.assertIsNotNone(candidate.candidate_sha)
        self.assertEqual(git(self.repo, "diff", "--check", self.base, candidate.candidate_sha), "")
        with self.assertRaises(ValueError):
            queue.publish(candidate.id, candidate.version)
        checked = queue.record_checks(candidate.id, candidate.version, VerificationResult(
            snapshot_id=candidate.candidate_snapshot_id,
            checks=(CommandResult(state="exited", exit_code=diff_check.returncode),),
        ))
        self.assertEqual(checked.state, "verified")
        with self.assertRaisesRegex(ValueError, "does not match"):
            queue.approve(MergeApproval(
                id=uuid4(), candidate_id=candidate.id, source_sha="0" * 40,
                expected_target_sha=self.base, candidate_sha=candidate.candidate_sha,
            ), checked.version)
        approved_candidate = queue.approve(MergeApproval(
            id=uuid4(), candidate_id=candidate.id, source_sha=worker_sha,
            expected_target_sha=self.base, candidate_sha=candidate.candidate_sha,
        ), checked.version)
        published = queue.publish(approved_candidate.id, approved_candidate.version)
        self.assertEqual(published.state, "published")
        self.assertEqual(git(self.repo, "rev-parse", INTEGRATION), candidate.candidate_sha)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.base)

        # 10. Integration state is distinct from branch completion and only merged after gates.
        for state in (Integration.PROPOSED, Integration.CHECKING, Integration.VERIFIED, Integration.MERGED):
            verified = scheduler.record_integration(
                project_id, UUID(lead_id), state, candidate.id, expected_version=verified.version,
            )
        self.assertEqual((verified.stage, verified.integration_state), (Stage.DONE, Integration.MERGED))
        with self.database.read(project_id) as repos:
            kinds = [event.kind for event in repos.events.after(limit=400)]
            self.assertIn("note.created", kinds)
            self.assertIn("verification.completed", kinds)
            self.assertIn("merge.candidate.changed", kinds)
            self.assertIn("merge.published", kinds)
            self.assertTrue(any(
                event.payload.get("integration_state") == "merged" for event in repos.events.after(limit=400)
            ))
            self.assertEqual(repos.tasks.get(UUID(unrelated_id)).execution_state, Execution.READY)
            self.assertEqual(repos.tasks.get(UUID(unrelated_id)).integration_state, Integration.PENDING)
