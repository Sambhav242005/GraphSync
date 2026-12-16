"""Independent security, isolation and recovery checks for the GraphSync factory.

These tests are deliberately written against the real services (SQLite, Git,
policy gateway, fact store, overlay service and hosted provider ports) rather
than reusing another suite's assertions. All provider and tool output is
treated as untrusted data: a check is only reported as passing when this file
actually executed it. Optional platform behaviour is recorded as a skip, not
as a verified result.
"""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4, uuid5

from fastapi.security import HTTPAuthorizationCredentials
from pydantic import SecretStr
from starlette.requests import Request

from app.api.projects import authenticate
from app.api.sql_api import SqlQuery, sql_query
from app.capabilities import CapabilityGateway, GatewayDenied
from app.chat.types import ChatMessage, ChatRequest
from app.cognition.extraction import EvidenceExtractor
from app.contracts.domain import (
    Evidence, GraphRecord, Project, Snapshot, SourceSpan, Task,
)
from app.contracts.ports import (
    AttemptIdentity, Selection, TaskContext, ToolRequest,
)
from app.db import Attempt, Database, Entity, Policy
from app.integrations.openai_compatible import ProviderUnavailable
from app.knowledge.facts import FactLayer, FactScope, FactState, FactsService, GraphFact
from app.knowledge.incremental import InvalidateRequest, StaleJobError
from app.knowledge.overlay import GraphOverlayService, GraphOverlayUpdate
from app.knowledge.graph import GraphService
from app.knowledge.graph_types import IndexGraphRequest
from app.knowledge.source_edit import GraphEditPreviewRequest, GraphSourceService
from app.projects.models import ProjectRegistration
from app.projects.service import ProjectError, ProjectService
from app.providers.hosted import HostedModelService
from app.providers.settings import ModelSettingsInput

MAIN = "refs/heads/main"
FEATURE = "refs/heads/feature"
NOW = datetime(2026, 11, 30, tzinfo=timezone.utc)
READ = Selection(capability_ids=("read-source",), reason_code="advisory")


def git(root: Path, *args: str, data: bytes | None = None) -> str:
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    result = subprocess.run(
        ["git", "-c", "core.autocrlf=false", "-c", "user.name=GraphSync QA",
         "-c", "user.email=qa@example.invalid", "-C", str(root), *args],
        input=data, capture_output=True, env=environment, timeout=20, check=False,
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr.decode(errors="replace"))
    return result.stdout.decode(errors="replace").strip()


class _RepoCase(unittest.TestCase):
    """A real two-branch Git repository with a migrated project-scoped database."""

    def setUp(self) -> None:
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.folder / "repo"
        self.root.mkdir()
        git(self.root, "init", "--initial-branch=main")
        self.write("src/core.py", "def login():\n    return 1\n")
        self.write("src/consumer.py", "from .core import login\ndef serve():\n    return login()\n")
        git(self.root, "add", "--all")
        git(self.root, "commit", "-m", "Integration base")
        self.main_commit = git(self.root, "rev-parse", "HEAD")
        git(self.root, "branch", "feature")
        git(self.root, "switch", "feature")
        self.write("src/branch_only.py", "def feature_only():\n    return True\n")
        git(self.root, "add", "--all")
        git(self.root, "commit", "-m", "Unmerged feature work")
        self.feature_commit = git(self.root, "rev-parse", "HEAD")
        git(self.root, "switch", "main")

        self.database = Database(self.folder / "state.sqlite3")
        self.database.migrate()
        self.projects = ProjectService(self.database)
        self.project = self.projects.register(ProjectRegistration(
            repo_root=str(self.root), integration_ref=MAIN,
            goal="Independent security and isolation verification.",
        )).project

    def write(self, relative: str, content: str, *, root: Path | None = None) -> None:
        target = (root or self.root) / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def scope(self, ref: str, commit: str) -> FactScope:
        return FactScope(ref=ref, commit_sha=commit)

    def fact(self, scope: FactScope, subject: str, path: str, value: dict) -> GraphFact:
        return GraphFact(
            id=uuid5(self.project.id, f"qa:{scope.ref}:{scope.commit_sha}:{subject}"),
            project_id=self.project.id, ref=scope.ref, commit_sha=scope.commit_sha,
            overlay_hash=scope.overlay_hash, overlay_generation=scope.overlay_generation,
            layer=FactLayer.STRUCTURAL, subject_id=subject, predicate="defines", value=value,
            status=FactState.OBSERVED,
            span=SourceSpan(path=path, start_line=1, end_line=2),
            source_hash="b" * 64, dependency_ids=(f"path:{path}",),
        )


class BranchIsolationTest(_RepoCase):
    def test_unmerged_feature_fact_is_never_reported_as_current_integration(self):
        service = FactsService(self.database, self.projects, provider_factory=lambda: None)
        integration = self.scope(MAIN, self.main_commit)
        feature = self.scope(FEATURE, self.feature_commit)
        service.publish(self.project.id, integration, (
            self.fact(integration, "login", "src/core.py", {"branch": "main"}),
        ))
        service.publish(self.project.id, feature, (
            self.fact(feature, "feature_only", "src/branch_only.py", {"branch": "feature"}),
        ))

        integration_view = service.view(self.project.id, integration)
        self.assertEqual([fact.subject_id for fact in integration_view.facts], ["login"])
        self.assertNotIn("feature_only", {fact.subject_id for fact in integration_view.facts})
        self.assertEqual([fact.value for fact in integration_view.facts], [{"branch": "main"}])

        feature_view = service.view(self.project.id, feature)
        self.assertEqual([fact.subject_id for fact in feature_view.facts], ["feature_only"])

        # A branch-local fact cannot be asked for as the integration snapshot.
        with self.assertRaises(ProjectError) as outside:
            service.view(self.project.id, self.scope(MAIN, self.feature_commit))
        self.assertEqual((outside.exception.code, outside.exception.status),
                         ("snapshot_mismatch", 409))
        with self.assertRaises(ProjectError) as forged:
            service.view(self.project.id, integration.model_copy(update={"snapshot_id": uuid4()}))
        self.assertEqual((forged.exception.code, forged.exception.status),
                         ("snapshot_changed", 409))

    def test_feature_tasks_and_graph_records_do_not_leak_into_main_snapshot(self):
        main_task = Task(id=uuid4(), project_id=self.project.id, title="Integration work",
                         target_ref=MAIN, acceptance=("stay on main",))
        feature_task = Task(id=uuid4(), project_id=self.project.id, title="Feature work",
                            target_ref=FEATURE, acceptance=("stay on feature",))
        main_snapshot = Snapshot(id=uuid4(), project_id=self.project.id, ref=MAIN,
                                 commit_sha=self.main_commit)
        feature_snapshot = Snapshot(id=uuid4(), project_id=self.project.id, ref=FEATURE,
                                    commit_sha=self.feature_commit)
        entity = Entity(id=uuid4(), project_id=self.project.id, kind="function", canonical_key="qa:login")
        main_evidence = Evidence(id=uuid4(), project_id=self.project.id, snapshot_id=main_snapshot.id,
                                 kind="source", content_hash="c" * 64,
                                 span=SourceSpan(path="src/core.py", start_line=1, end_line=2))
        feature_evidence = Evidence(id=uuid4(), project_id=self.project.id, snapshot_id=feature_snapshot.id,
                                    kind="source", content_hash="d" * 64,
                                    span=SourceSpan(path="src/branch_only.py", start_line=1, end_line=2))
        main_record = GraphRecord(
            id=uuid4(), project_id=self.project.id, snapshot_id=main_snapshot.id, layer="structural",
            subject_id=entity.id, predicate="defines", value={"branch": "main"},
            evidence_ids=(main_evidence.id,), status="observed", revision=1,
        )
        feature_record = GraphRecord(
            id=uuid4(), project_id=self.project.id, snapshot_id=feature_snapshot.id, layer="structural",
            subject_id=entity.id, predicate="defines", value={"branch": "feature"},
            evidence_ids=(feature_evidence.id,), status="observed", revision=1,
        )
        with self.database.transaction(self.project.id) as repos:
            repos.tasks.add(main_task)
            repos.tasks.add(feature_task)
            for snapshot in (main_snapshot, feature_snapshot):
                repos.snapshots.add(snapshot)
            for evidence in (main_evidence, feature_evidence):
                repos.evidence.add(evidence)
            repos.entities.add(entity)
            repos.graph.add(main_record)
            repos.graph.add(feature_record)

        with self.database.read(self.project.id) as repos:
            self.assertEqual([task.id for task in repos.tasks.for_ref(MAIN)], [main_task.id])
            self.assertEqual([task.id for task in repos.tasks.for_ref(FEATURE)], [feature_task.id])
            self.assertEqual([record.id for record in repos.graph.for_snapshot(main_snapshot.id)],
                             [main_record.id])
            self.assertEqual([record.id for record in repos.graph.for_snapshot(feature_snapshot.id)],
                             [feature_record.id])
        with self.database.read(uuid4()) as foreign:
            self.assertEqual(foreign.tasks.for_ref(MAIN), [])
            self.assertEqual(foreign.graph.for_snapshot(main_snapshot.id), [])


class SqlDenialTest(_RepoCase):
    def request(self) -> Request:
        scope = {
            "type": "http", "http_version": "1.1", "method": "POST", "scheme": "http",
            "path": "/", "raw_path": b"/", "query_string": b"", "headers": [],
            "client": ("127.0.0.1", 1234), "server": ("127.0.0.1", 8000),
            "app": SimpleNamespace(state=SimpleNamespace(database=self.database)),
        }
        return Request(scope)

    def query(self, **fields) -> SqlQuery:
        return SqlQuery(view="facts", **fields)

    def denial(self, query: SqlQuery) -> ProjectError:
        with self.assertRaises(ProjectError) as raised:
            sql_query(self.project.id, query, self.request())
        return raised.exception

    def test_raw_statement_attach_and_arbitrary_path_are_denied_before_sql_runs(self):
        cases = {
            "statement": self.query(statement="UPDATE graph_facts SET value_json='x'"),
            "attach": self.query(statement="ATTACH DATABASE '/tmp/leak.db' AS leak"),
            "path": self.query(path="../../etc/passwd"),
        }
        with patch("app.api.sql_api._selector", side_effect=AssertionError("SQL was issued")):
            for label, query in cases.items():
                with self.subTest(case=label):
                    error = self.denial(query)
                    self.assertEqual(error.status, 403)
        self.assertEqual(self.denial(cases["statement"]).code, "sql_statement_denied")
        self.assertEqual(self.denial(cases["attach"]).code, "sql_statement_denied")
        self.assertEqual(self.denial(cases["path"]).code, "sql_arbitrary_path")

        # A forbidden keyword cannot be smuggled through a structured filter.
        smuggled = self.denial(self.query(subject="x' OR 1=1; DROP TABLE projects--"))
        self.assertEqual(smuggled.code, "sql_denied")
        oversized = self.denial(self.query(limit=201))
        self.assertEqual((oversized.code, oversized.status), ("sql_limit_exceeded", 422))

    def test_project_scoped_view_cannot_read_foreign_rows(self):
        other = Project(id=uuid4(), repo_root=str(self.folder / "other"), integration_ref=MAIN,
                        goal="Foreign project", policy_version=1)
        with self.database.transaction(other.id) as repos:
            repos.projects.add(other)
            repos.connection.execute(
                """INSERT INTO graph_facts
                   (id, project_id, ref, commit_sha, layer, subject_id, predicate, value_json,
                    status, version, created_at)
                   VALUES (?, ?, ?, ?, 'structural', ?, 'defines', ?, 'observed', 1, ?)""",
                (str(uuid4()), str(other.id), MAIN, self.main_commit, "foreign_only",
                 json.dumps({"secret": "foreign-row"}), NOW.isoformat()),
            )
        result = sql_query(self.project.id, self.query(), self.request())
        self.assertEqual(result.row_count, 0)
        self.assertNotIn("foreign-row", repr(result))
        self.assertNotIn("foreign_only", repr(result))


class GrantLifecycleTest(_RepoCase):
    def setUp(self) -> None:
        super().setUp()
        git(self.root, "commit", "--allow-empty", "-m", "Grant fixtures")
        commit = git(self.root, "rev-parse", "HEAD")
        source = Snapshot(id=uuid4(), project_id=self.project.id, ref=MAIN,
                          commit_sha=commit, state="ready")
        task = Task(id=uuid4(), project_id=self.project.id, title="Read source",
                    target_ref=MAIN, planned_paths=("src",), acceptance=("read only",))
        self.identity = AttemptIdentity(
            project_id=self.project.id, attempt_id=uuid4(), task_id=task.id, snapshot_id=source.id,
        )
        self.context = TaskContext(identity=self.identity, role="frontend", summary="untrusted",
                                   allowed_paths=("src",))
        self.gateway = CapabilityGateway(self.database, clock=lambda: self.now)
        self.now = NOW
        with self.database.transaction(self.project.id) as repos:
            repos.snapshots.add(source)
            repos.tasks.add(task)
            repos.attempts.add(Attempt(
                id=self.identity.attempt_id, project_id=self.project.id, task_id=task.id,
                snapshot_id=source.id, state="running", created_at=NOW,
            ))
        # Registration already created the empty policy version 1.
        self.policy({"effect": "allow", "capability_id": "read-source", "roles": ["frontend"],
                     "providers": ["local"], "refs": [MAIN], "tasks": [str(task.id)],
                     "paths": ["src"]}, version=2, max_grant_seconds=10)

    def policy(self, rule: dict, *, version: int, **limits) -> None:
        with self.database.transaction(self.project.id) as repos:
            repos.policies.add(Policy(project_id=self.project.id, version=version, created_at=NOW,
                                      rules=(rule,), limits=limits, approval_id=uuid4()))
            repos.projects.activate_policy(version, expected_version=version - 1)

    def issue(self):
        return self.gateway.issue(READ, self.context)

    def invoke(self, grant, request):
        return self.gateway.invoke(self.project.id, grant.credential.get_secret_value(), request)

    def tool(self, grant):
        return ToolRequest(request_id=uuid4(), grant_id=grant.grant.id, capability_id="read-source",
                           arguments={"path": "src/core.py"})

    def test_revocation_and_expiry_take_effect_on_the_very_next_call(self):
        live = self.issue()
        # The first call hits the real read-only handler on a committed blob.
        self.assertTrue(self.invoke(live, self.tool(live)).authorization.allowed)
        self.assertTrue(self.gateway.revoke(self.project.id, live.grant.id))
        with patch("app.capabilities.gateway.read_source") as handler:
            denied = self.invoke(live, self.tool(live))
            self.assertEqual(denied.authorization.reason_code, "grant_revoked")
            self.assertEqual(denied.authorization.allowed, False)
            self.assertIsNone(denied.result)
            handler.assert_not_called()

        expiring = self.issue()
        self.assertEqual(expiring.grant.expires_at, self.now + timedelta(seconds=10))
        self.now = expiring.grant.expires_at
        with patch("app.capabilities.gateway.read_source") as handler:
            expired = self.invoke(expiring, self.tool(expiring))
            self.assertEqual(expired.authorization.reason_code, "grant_expired")
            handler.assert_not_called()
        # Revocation is per grant: a fresh manifest is still issued and usable.
        fresh = self.issue()
        self.assertTrue(self.invoke(fresh, self.tool(fresh)).authorization.allowed)

    def test_revoked_grant_never_writes_an_allowed_audit_entry(self):
        grant = self.issue()
        self.assertTrue(self.invoke(grant, self.tool(grant)).authorization.allowed)
        self.gateway.revoke(self.project.id, grant.grant.id)
        self.assertEqual(self.invoke(grant, self.tool(grant)).authorization.reason_code,
                         "grant_revoked")
        with self.database.read(self.project.id) as repos:
            entries = repos.capability_audit.for_attempt(self.identity.attempt_id)
        self.assertEqual([entry.reason_code for entry in entries], ["allowed", "grant_revoked"])
        self.assertNotIn(grant.credential.get_secret_value(), repr(entries))


class SecretAndProviderTest(_RepoCase):
    KEY = "sk-qa-secret-9876"
    HINT = "9876"

    class FakeTransport:
        """Deterministic offline transport; replies are untrusted test data."""

        def __init__(self, replies):
            self.replies = list(replies)
            self.calls = 0

        def __call__(self, method, path, payload, timeout):
            self.calls += 1
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply

    def fake_transport(self, *replies):
        return self.FakeTransport(replies)

    def completion(self, content="OK"):
        return {
            "model": "qa-model",
            "choices": [{"message": {"content": content, "tool_calls": []}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        }

    def service(self, *replies):
        transport = self.fake_transport(*replies)
        return HostedModelService(
            self.database, transport=transport,
            scope_validator=lambda _request: Snapshot(
                id=uuid4(), project_id=self.project.id, ref=MAIN,
                commit_sha=self.main_commit, state="ready",
            ),
            tool_executor=lambda *_: None, allow_nonloopback=False,
        )

    def request(self):
        return ChatRequest(
            snapshot_id=uuid4(), ref=MAIN, commit_sha=self.main_commit,
            messages=(ChatMessage(role="user", content="Where is login?"),),
        )

    def configure(self, service):
        return service.save(ModelSettingsInput(
            provider="openai-compatible", base_url="http://127.0.0.1:11434",
            model="qa-model", api_key=self.KEY,
        ))

    def test_key_is_absent_from_database_settings_api_and_logs(self):
        service = self.service(self.completion())
        settings = self.configure(service)
        self.assertEqual(settings.key_hint, self.HINT)
        self.assertNotIn(self.KEY, json.dumps(settings.model_dump(mode="json")))
        self.assertNotIn(self.KEY, repr(settings))
        probe = service.probe()
        self.assertTrue(probe.ok)
        self.assertNotIn(self.KEY, repr(probe))

        records = []

        class Collector(logging.Handler):
            def emit(handler, record):  # noqa: N805 - small local collector
                records.append(record.getMessage() + repr(record.args))

        collector = Collector()
        logging.getLogger().addHandler(collector)
        try:
            reply = service.chat(self.request())
        finally:
            logging.getLogger().removeHandler(collector)
        self.assertNotIn(self.KEY, "\n".join(records))
        self.assertNotIn(self.KEY, json.dumps(reply.model_dump(mode="json")))

        with self.database.read(uuid4()) as repos:
            columns = {row["name"] for row in repos.connection.execute(
                "PRAGMA table_info(operator_settings)")}
            self.assertFalse({"key", "api_key", "secret"} & columns)
            dump = []
            for table, in repos.connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                dump.append(repr(list(repos.connection.execute(f"SELECT * FROM {table}"))))
        self.assertNotIn(self.KEY, "\n".join(dump))

        with patch.dict(os.environ, {"GRAPHSYNC_API_TOKEN": "qa-token"}):
            credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="qa-token")
            self.assertIsNone(authenticate(credentials))
        self.assertNotIn(self.KEY, repr(service.settings()))

    def test_key_file_is_private_on_posix(self):
        if os.name != "posix":
            self.skipTest("POSIX mode bits are not available on this Windows runner")
        store = SecretStoreForTest(self.database.path)
        store.write(self.KEY)
        self.assertEqual(store.path.stat().st_mode & 0o077, 0)
        self.assertEqual(store.read().get_secret_value(), self.KEY)
        store.path.chmod(0o644)
        with self.assertRaises(SecretStoreErrorForTest):
            store.read()

    def test_provider_failure_and_abstention_are_truthful(self):
        failing = self.service(ProviderUnavailable(f"provider_down:{self.KEY}"))
        self.configure(failing)
        reply = failing.chat(self.request())
        self.assertEqual(reply.stopped_reason, "unavailable")
        self.assertEqual(reply.answer, "The hosted model is temporarily unavailable.")
        self.assertEqual(reply.tool_calls, ())
        self.assertNotIn(self.KEY, reply.answer)

        failing._transport.replies.append(ProviderUnavailable(f"probe_down:{self.KEY}"))
        probe = failing.probe()
        self.assertFalse(probe.ok)
        self.assertNotIn(self.KEY, probe.detail)

        unconfigured = self.service()
        unconfigured.delete()  # settings are server-global; clear the key written above
        truthful = unconfigured.chat(self.request())
        self.assertEqual(truthful.stopped_reason, "unavailable")
        self.assertIn("not configured", truthful.answer)
        self.assertEqual(truthful.usage.model, "none")

        # Extraction abstains instead of inventing candidates when a provider misbehaves.
        excerpt = "The owner is Zoë."
        snapshot = Snapshot(id=uuid4(), project_id=self.project.id, ref=MAIN,
                            commit_sha=self.main_commit)
        evidence = Evidence(id=uuid4(), project_id=self.project.id, snapshot_id=snapshot.id,
                            kind="note", content_hash=sha256(excerpt.encode("utf-8")).hexdigest(),
                            source_id=uuid4())
        from app.contracts.ports import ExtractionRequest, ModelLimits
        extraction = ExtractionRequest(
            snapshot=snapshot, evidence=evidence, excerpt=excerpt,
            allowed_predicates=("owner",),
            limits=ModelLimits(max_input_bytes=4096, max_output_tokens=64, max_requests=1),
        )
        provider = Mock()
        provider.extract.return_value = ()
        abstained = EvidenceExtractor(provider, provider_version="qa-stub").review(extraction)
        self.assertEqual(abstained.mode, "abstained")
        self.assertEqual(abstained.candidates, ())
        self.assertTrue(abstained.reason_code)
        self.assertEqual(EvidenceExtractor().review(extraction).reason_code, "provider_unconfigured")


# Imported lazily so the skip above remains honest on platforms without POSIX modes.
from app.db.operator_settings import SecretStore as SecretStoreForTest  # noqa: E402
from app.db.operator_settings import SecretStoreError as SecretStoreErrorForTest  # noqa: E402


class StaleOverlayTest(_RepoCase):
    def setUp(self) -> None:
        super().setUp()
        target = self.root / "src" / "core.py"
        target.write_bytes(b"def helper():\n    return 7\n")
        git(self.root, "add", "--all")
        git(self.root, "commit", "-m", "Source for overlay")
        self.commit = git(self.root, "rev-parse", "HEAD")
        self.graphs = GraphService(self.database, self.projects)
        self.sources = GraphSourceService(self.database, self.graphs)
        inventory = self.projects.branches(self.project.id).snapshots
        main = next(item for item in inventory if item.ref == MAIN)
        self.scope = IndexGraphRequest(snapshot_id=main.id, ref=MAIN, commit_sha=main.commit_sha)
        self.graph = self.graphs.index(self.project.id, self.scope)
        self.proof = next(node.evidence for node in self.graph.nodes
                          if node.path == "src/core.py" and node.name == "helper")
        self.overlays = GraphOverlayService(self.sources, max_sessions=3, lifetime=60,
                                            clock=lambda: self.clock[0])
        self.clock = [0.0]

    def draft(self, replacement: str) -> GraphEditPreviewRequest:
        return GraphEditPreviewRequest(
            **self.scope.model_dump(), evidence_id=self.proof.id, replacement=replacement,
            expected_content_hash=self.proof.content_hash,
        )

    def test_stale_generation_scope_and_expiry_are_rejected(self):
        first = self.overlays.create(self.project.id, self.draft("def helper():\n    return 8"))
        self.assertEqual(first.generation, 1)
        stale = GraphOverlayUpdate(**self.draft("def helper():\n    return 9").model_dump(),
                                   expected_generation=1)
        changed = self.overlays.update(self.project.id, stale, first.session_id)
        self.assertEqual(changed.generation, 2)

        with self.assertRaises(ProjectError) as conflict:
            self.overlays.update(self.project.id, stale, first.session_id)
        self.assertEqual((conflict.exception.status, conflict.exception.code),
                         (409, "overlay_version_conflict"))

        with self.assertRaises(ProjectError) as wrong_scope:
            self.overlays.get(self.project.id, self.scope.model_copy(update={
                "snapshot_id": uuid4(),
            }), first.session_id)
        self.assertEqual(wrong_scope.exception.code, "overlay_not_found")

        self.clock[0] = 61.0
        with self.assertRaises(ProjectError) as expired:
            self.overlays.get(self.project.id, self.scope, first.session_id)
        self.assertEqual(expired.exception.code, "overlay_not_found")

    def test_base_ref_movement_invalidates_shadow_session(self):
        first = self.overlays.create(self.project.id, self.draft("def helper():\n    return 8"))
        git(self.root, "commit", "--allow-empty", "-m", "Move integration head")
        with self.assertRaises(ProjectError) as moved:
            self.overlays.get(self.project.id, self.scope, first.session_id)
        self.assertEqual(moved.exception.code, "snapshot_changed")

    def test_fact_publication_fences_the_overlay_generation(self):
        from app.knowledge.facts import FactsStore
        with self.database.transaction(self.project.id) as repos:
            generation = FactsStore(repos.connection, self.project.id).watch(
                MAIN, self.commit, "a" * 64)
        service = FactsService(self.database, self.projects, provider_factory=lambda: None)
        scope = FactScope(ref=MAIN, commit_sha=self.commit, overlay_hash="a" * 64,
                          overlay_generation=generation)
        fact = self.fact(scope, "helper", "src/core.py", {"value": 7})
        service.publish(self.project.id, scope, (fact,))
        self.assertEqual([item.subject_id for item in service.view(self.project.id, scope).facts],
                         ["helper"])
        with self.assertRaises(StaleJobError):
            service.publish(self.project.id, scope.model_copy(update={
                "overlay_generation": generation - 1,
            }), (self.fact(scope, "helper", "src/core.py", {"value": 8}),))


class WriterRecoveryTest(_RepoCase):
    def test_interrupted_writer_leaves_no_uncommitted_event_and_reopens_cleanly(self):
        backend_root = Path(__file__).resolve().parents[1]
        script = """
import os
from pathlib import Path
import sys
from uuid import UUID
from app.db import Database

with Database(Path(sys.argv[1])).transaction(UUID(sys.argv[2])) as repos:
    repos.events.append('task.changed', {'uncommitted': True})
    os._exit(19)
"""
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(backend_root) + os.pathsep + environment.get("PYTHONPATH", "")
        result = subprocess.run(
            [sys.executable, "-B", "-c", script, str(self.database.path), str(self.project.id)],
            env=environment, capture_output=True, timeout=30, check=False,
        )
        self.assertEqual(result.returncode, 19, result.stderr.decode(errors="replace"))
        self.database.migrate()
        with self.database.transaction(self.project.id) as repos:
            self.assertEqual(repos.events.after(), [])
            self.assertEqual(repos.events.append("task.changed", {"recovered": True}).seq, 1)
        with self.database.read(uuid4()) as foreign:
            self.assertEqual(foreign.events.after(), [])


if __name__ == "__main__":
    unittest.main()
