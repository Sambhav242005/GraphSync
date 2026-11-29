"""Offline checks of gateway authorization and a real immutable Git source."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.capabilities import CapabilityGateway, GatewayDenied
from app.contracts.domain import ExecutionState, Project, Snapshot, Task
from app.contracts.ports import AttemptIdentity, Selection, TaskContext, ToolRequest
from app.db import Attempt, Database, Policy

MAIN = "refs/heads/main"
NOW = datetime(2026, 11, 29, tzinfo=timezone.utc)
READ = Selection(capability_ids=("read-source",), reason_code="advisory")


class CapabilityGatewayTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.root = root / "repo"
        self.root.mkdir()
        self._git("init", "--initial-branch=main")
        for path, content in {
            "src/public.txt": "committed contents",
            "src/private/info.txt": "private fixture",
            "src-other/content.txt": "different path prefix",
            ".env.local": "secret fixture",
            "src/service.PEM": "key fixture",
            "src/credentials.json": "credentials fixture",
            "src/secrets.yml": "secrets fixture",
            "src/keys/id_ed25519": "ssh fixture",
        }.items():
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        self._git("add", "--", "src", "src-other", ".env.local")
        blob = self._git("hash-object", "-w", "--stdin", data="../../outside.txt")
        self._git("update-index", "--add", "--cacheinfo", f"120000,{blob},src/linked.txt")
        self._git("commit", "-m", "Add policy test fixtures")
        sha = self._git("rev-parse", "HEAD")
        self.database = Database(root / "db" / "factory.sqlite3")
        self.database.migrate()
        self.project_id = uuid4()
        self.source = Snapshot(id=uuid4(), project_id=self.project_id, ref=MAIN, commit_sha=sha, state="ready")
        task = Task(
            id=uuid4(), project_id=self.project_id, title="Test", acceptance=("Check reads",),
            target_ref=MAIN, planned_paths=("src",),
        )
        self.assignment = AttemptIdentity(
            project_id=self.project_id, attempt_id=uuid4(), task_id=task.id, snapshot_id=self.source.id,
        )
        self.context = TaskContext(
            identity=self.assignment, role="frontend", summary="Untrusted task text", allowed_paths=("src", "src-other"),
        )
        self.now = NOW
        self.gateway = CapabilityGateway(self.database, clock=lambda: self.now)
        with self.database.transaction(self.project_id) as repos:
            repos.projects.add(Project(
                id=self.project_id, repo_root=str(self.root), integration_ref=MAIN, goal="Test gateway", policy_version=1,
            ))
            repos.snapshots.add(self.source)
            repos.tasks.add(task)
            repos.attempts.add(Attempt(
                id=self.assignment.attempt_id, project_id=self.project_id, task_id=task.id,
                snapshot_id=self.source.id, state=ExecutionState.RUNNING, created_at=NOW,
            ))
            repos.policies.add(Policy(project_id=self.project_id, version=1, created_at=NOW, rules=()))

    def _git(self, *arguments, data=None):
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        result = subprocess.run(
            ["git", "-c", "user.name=GraphSync Test", "-c", "user.email=tests@example.invalid",
             "-C", str(self.root), *arguments], text=True, input=data, capture_output=True, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def rule(self, effect="allow", capability_id="read-source", paths=("src",), **fields):
        return {
            "effect": effect, "capability_id": capability_id, "roles": ["frontend"], "providers": ["local"],
            "refs": [MAIN], "tasks": [str(self.assignment.task_id)], "paths": list(paths), **fields,
        }

    def policy(self, *rules, version=2, approval=True, **limits):
        policy = Policy(
            project_id=self.project_id, version=version, created_at=NOW, rules=rules,
            approval_id=uuid4() if approval else None, limits=limits,
        )
        with self.database.transaction(self.project_id) as repos:
            repos.policies.add(policy)
            repos.projects.activate_policy(version, expected_version=version - 1)

    def tool(self, grant, path="src/public.txt", *, capability="read-source", request_id=None, **args):
        return ToolRequest(
            request_id=request_id or uuid4(), grant_id=grant.grant.id, capability_id=capability,
            arguments={"path": path, **args},
        )

    def call(self, grant, request, *, token=None):
        credential = grant.credential.get_secret_value() if token is None else token
        return self.gateway.invoke(self.project_id, credential, request)

    def test_default_deny_policy_approval_and_unsupported_host(self):
        with self.assertRaisesRegex(GatewayDenied, "policy_denied"):
            self.gateway.issue(READ, self.context)
        self.policy(self.rule(), approval=False)
        with self.assertRaisesRegex(GatewayDenied, "policy_approval_required"):
            self.gateway.issue(READ, self.context)
        self.policy(self.rule(), version=3)
        with self.assertRaisesRegex(GatewayDenied, "host_unavailable"):
            self.gateway.issue(READ, self.context, provider="hosted")
        with self.assertRaisesRegex(GatewayDenied, "policy_denied"):
            self.gateway.issue(READ, self.context.model_copy(update={"role": "nonfrontend"}))

    def test_paths_and_scope_are_intersected_and_checkout_is_not_read(self):
        self.policy(self.rule(), self.rule("deny", paths=("src/private",)))
        grant = self.gateway.issue(READ, self.context)
        self.assertEqual(grant.grant.allowed_paths, ("src",))
        (self.root / "src/public.txt").write_text("dirty human contents", encoding="utf-8")
        result = self.call(grant, self.tool(grant))
        self.assertTrue(result.authorization.allowed)
        self.assertEqual(result.result.text, "committed contents")
        self.assertEqual(result.result.commit_sha, self.source.commit_sha)
        self.assertEqual((self.root / "src/public.txt").read_text(encoding="utf-8"), "dirty human contents")

        with patch("app.capabilities.gateway.read_source") as handler:
            for path in ("src/private/info.txt", "src-other/content.txt"):
                result = self.call(grant, self.tool(grant, path))
                self.assertEqual(result.authorization.reason_code, "path_denied")
            for path in (
                "src/../.git/config", "../outside.txt", "C:/outside.txt", ".git/config", ".env.local",
                "src/service.PEM", "src/credentials.json", "src/secrets.yml", "src/keys/id_ed25519",
            ):
                result = self.call(grant, self.tool(grant, path))
                self.assertEqual(result.authorization.reason_code, "arguments_invalid")
            handler.assert_not_called()
        symlink = self.call(grant, self.tool(grant, "src/linked.txt"))
        self.assertEqual(symlink.authorization.reason_code, "source_type_denied")
        self.assertIsNone(symlink.result)

    def test_deny_overrides_allow_and_no_registered_effect_handler_exists(self):
        self.policy(self.rule(), self.rule("deny", paths=()), self.rule(capability_id="deploy-prod"))
        with self.assertRaisesRegex(GatewayDenied, "policy_denied"):
            self.gateway.issue(READ, self.context)
        self.policy(self.rule(), self.rule(capability_id="deploy-prod"), version=3)
        with self.assertRaisesRegex(GatewayDenied, "capability_unavailable"):
            self.gateway.issue(Selection(capability_ids=("deploy-prod",), reason_code="model"), self.context)
        grant = self.gateway.issue(READ, self.context)
        marker = self.root.parent / "would-write.txt"
        with patch("app.capabilities.gateway.read_source", side_effect=lambda *_: marker.write_text("effect")) as handler:
            for unsupported in ("deploy-prod", "shell", "direct-mcp"):
                decision = self.call(grant, self.tool(grant, capability=unsupported)).authorization
                self.assertFalse(decision.allowed)
                self.assertEqual(decision.reason_code, "capability_unavailable")
            handler.assert_not_called()
        self.assertFalse(marker.exists())

    def test_tokens_cannot_be_used_for_another_grant_or_project_and_never_persist_raw(self):
        self.policy(self.rule())
        first = self.gateway.issue(READ, self.context)
        second = self.gateway.issue(READ, self.context)
        raw = first.credential.get_secret_value()
        with self.assertLogs("app.capabilities.gateway", level="WARNING") as logged:
            denied = self.call(first, self.tool(second))
            foreign = self.gateway.invoke(uuid4(), raw, self.tool(first))
        self.assertEqual(denied.authorization.reason_code, "unauthenticated")
        self.assertEqual(foreign.authorization.reason_code, "unauthenticated")
        self.assertNotIn(raw, "".join(logged.output))
        self.assertNotIn(raw, repr(first))
        with self.database.read(self.project_id) as repos:
            binding = repos.capability_audit.binding(first.grant.id)
            self.assertEqual(len(binding.token_hash), 64)
            self.assertNotEqual(binding.token_hash, raw)
            self.assertEqual(repos.capability_audit.for_attempt(self.assignment.attempt_id), ())
            self.assertNotIn(raw, repr(repos.events.after()))

    def test_expiry_revocation_policy_version_and_task_scope_narrowing(self):
        self.policy(self.rule(), max_grant_seconds=10)
        first = self.gateway.issue(READ, self.context, ttl_seconds=60)
        self.assertEqual(first.grant.expires_at, NOW + timedelta(seconds=10))
        self.now = first.grant.expires_at
        self.assertEqual(self.call(first, self.tool(first)).authorization.reason_code, "grant_expired")
        second = self.gateway.issue(READ, self.context)
        self.assertTrue(self.gateway.revoke(self.project_id, second.grant.id))
        self.assertFalse(self.gateway.revoke(self.project_id, second.grant.id))
        self.assertEqual(self.call(second, self.tool(second)).authorization.reason_code, "grant_revoked")
        third = self.gateway.issue(READ, self.context)
        self.policy(self.rule(), version=3)
        self.assertEqual(self.call(third, self.tool(third)).authorization.reason_code, "policy_changed")
        fourth = self.gateway.issue(READ, self.context)
        with self.database.transaction(self.project_id) as repos:
            task = repos.tasks.get(self.assignment.task_id)
            narrowed = task.model_copy(update={"version": task.version + 1, "planned_paths": ("src/new",)})
            repos.tasks.update(narrowed, expected_version=task.version)
        self.assertEqual(self.call(fourth, self.tool(fourth)).authorization.reason_code, "path_denied")

    def test_argument_limits_budget_and_redacted_audit(self):
        self.policy(self.rule(), max_calls=1, max_read_bytes=32)
        grant = self.gateway.issue(READ, self.context)
        extra = self.tool(grant, secret_field="untrusted-secret-fixture")
        self.assertEqual(self.call(grant, extra).authorization.reason_code, "arguments_invalid")
        exceeded = self.tool(grant, max_bytes=64)
        self.assertEqual(self.call(grant, exceeded).authorization.reason_code, "argument_limit_exceeded")

        allowed = self.tool(grant)
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(lambda _: self.call(grant, allowed), range(2)))
        self.assertCountEqual([result.authorization.reason_code for result in results], ["allowed", "request_replayed"])
        refreshed = self.gateway.issue(READ, self.context)
        replay = self.tool(refreshed, request_id=allowed.request_id)
        self.assertEqual(self.call(refreshed, replay).authorization.reason_code, "request_replayed")
        self.assertEqual(
            self.call(refreshed, self.tool(refreshed)).authorization.reason_code, "call_budget_exhausted",
        )
        with self.database.read(self.project_id) as repos:
            audit = repos.capability_audit.for_attempt(self.assignment.attempt_id)
            events = repos.events.after()
            self.assertEqual([entry.reason_code for entry in audit], [
                "arguments_invalid", "argument_limit_exceeded", "allowed", "call_budget_exhausted",
            ])
            self.assertNotIn("untrusted-secret-fixture", repr(audit) + repr(events))
            self.assertNotIn("committed contents", repr(audit) + repr(events))

    def test_live_attempt_state_is_required_for_invocation(self):
        self.policy(self.rule())
        grant = self.gateway.issue(READ, self.context)
        with self.database.transaction(self.project_id) as repos:
            attempt = repos.attempts.get(self.assignment.attempt_id)
            repos.attempts.update(attempt.model_copy(update={"state": ExecutionState.PAUSED}))
        with patch("app.capabilities.gateway.read_source") as handler:
            result = self.call(grant, self.tool(grant))
            self.assertEqual(result.authorization.reason_code, "attempt_scope_unavailable")
            handler.assert_not_called()
