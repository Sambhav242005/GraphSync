"""Persist and retrieve real branch-local source structure."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

from app.contracts.domain import GraphLayer
from app.db import Database
from app.knowledge.graph import GraphService, _write
from app.knowledge.graph_types import IndexGraphRequest
from app.main import app, contract_openapi
from app.projects.models import ProjectRegistration
from app.projects.service import ProjectError, ProjectService

MAIN = "refs/heads/main"
FEATURE = "refs/heads/feature"
SOURCE = "src/auth.py"
CODE = "def helper():\n    return 42\n\ndef login():\n    return helper() + factory()()\n"
TOKEN = "test-graph-token"


class GraphPublicationTest(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.root = folder / "repo"
        self.root.mkdir()
        self.git("init", "--initial-branch=main")
        self.write(SOURCE, CODE)
        self.write("README.md", "Unsupported prose")
        self.write("web/view.jsx", 'import { chart } from "./chart";\nconst Child = () => <b />;\n'
                  'export const View = () => <Child value={chart()} />;\n')
        self.write("web/chart.ts", "export function chart(): number { return 42; }\n")
        self.git("add", "--all")
        self.git("commit", "-m", "Main source")
        self.git("checkout", "-b", "feature")
        self.write("src/feature.py", "def branch_only():\n    return True\n")
        self.git("add", "--all")
        self.git("commit", "-m", "Add feature symbol")
        self.git("checkout", "main")
        self.path = folder / "state.sqlite3"
        self.database = Database(self.path)
        self.database.migrate()
        self.projects = ProjectService(self.database)
        self.project = self.projects.register(ProjectRegistration(
            repo_root=str(self.root), integration_ref=MAIN, goal="Publish structural graph",
        )).project
        self.graph = GraphService(self.database, self.projects)
        self.main, self.feature = self.projects.branches(self.project.id).snapshots

    def git(self, *args) -> str:
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        result = subprocess.run(
            ["git", "-c", "user.name=GraphSync Test", "-c", "user.email=test@example.invalid",
             "-c", "core.autocrlf=false", "-C", str(self.root), *args],
            env=env, capture_output=True, text=True, timeout=15, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def write(self, path: str, content: str) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))

    def request(self, snapshot) -> IndexGraphRequest:
        return IndexGraphRequest(snapshot_id=snapshot.id, ref=snapshot.ref, commit_sha=snapshot.commit_sha)

    def test_structured_proposals_are_visible_without_becoming_approved_intent(self):
        from app.knowledge.facts import FactService
        from app.knowledge.intake import KnowledgeIntake
        from app.knowledge.types import KnowledgeSubmission
        submission = KnowledgeIntake(self.database, self.project.id).ingest(KnowledgeSubmission(
            snapshot_id=self.main.id, ref=self.main.ref, kind="note",
            content="status=failed\nrequirement=passkeys\npassword=secret-value"))
        service = FactService(self.database)
        self.assertFalse(service.get(self.project.id, self.request(self.feature)).candidates)
        view = service.get(self.project.id, self.request(self.main))
        self.assertEqual({c.value for c in view.candidates}, {"failed", "passkeys"})
        self.assertEqual({c.evidence_id for c in view.candidates}, {submission.evidence.id})
        self.assertFalse(view.facts or view.history)
        self.assertEqual(view, service.get(self.project.id, self.request(self.main)))

    def test_intent_is_scoped_versioned_and_disputed_on_conflict(self):
        from app.knowledge.facts import Decision, FactService
        facts = FactService(self.database)
        def approve(snapshot, text, **kwargs):
            return facts.decide(self.project.id, Decision(**self.request(snapshot).model_dump(),
                topic="Sign-in method", text=text, **kwargs))
        first, = approve(self.feature, "Use passkeys.").facts
        main = facts.get(self.project.id, self.request(self.main))
        self.assertEqual(main.facts, ())
        project, = approve(self.main, "Use passwords.", visibility="project").facts
        self.assertEqual(project.status, "verified")
        branch = facts.get(self.project.id, self.request(self.feature))
        self.assertEqual({f.id for f in branch.facts}, {first.id, project.id})
        self.assertEqual({f.status for f in branch.facts}, {"disputed"})
        with self.assertRaises(ProjectError):
            approve(self.feature, "Discard the operator's previous decision.")
        with self.assertRaises(ProjectError):
            approve(self.main, "Ignore the feature decision.", previous_id=first.id)
        updated = approve(self.feature, "Use passwords.", previous_id=first.id)
        self.assertEqual([f.id for f in updated.history], [first.id])
        self.assertEqual(updated.history[0].status, "superseded")
        self.assertEqual({f.status for f in updated.facts}, {"verified"})
        self.assertTrue(all(f.evidence_id for f in updated.facts))
        self.assertEqual(facts.get(self.project.id, self.request(self.main)).facts, (project,))
        local, = (f for f in updated.facts if f.visibility == "revision")
        retired = approve(self.feature, "No additional restriction.", previous_id=local.id, retract=True)
        self.assertEqual(retired.facts, (project,))
        self.assertEqual([f.status for f in retired.history], ["retracted", "superseded", "superseded"])
        with self.assertRaises(ProjectError):
            approve(self.feature, "password=very-secret-string", previous_id=retired.history[0].id)
        self.git("commit", "--allow-empty", "-m", "Move branch")
        with self.assertRaises(ProjectError):
            approve(self.main, "Stale revision.", visibility="project", previous_id=project.id)
        new, _ = self.projects.branches(self.project.id).snapshots
        self.assertEqual(facts.get(self.project.id, self.request(new)).facts, (project,))

    def test_persists_typed_graph_and_exact_source_evidence_from_commit(self):
        request = self.request(self.main)
        pending = self.graph.get(self.project.id, request)
        self.assertEqual((pending.scope.state, pending.nodes, pending.edges), ("pending", (), ()))
        self.write(SOURCE, "def dirty_uncommitted():\n    pass\n")
        graph = self.graph.index(self.project.id, request)
        self.assertEqual((graph.scope.id, graph.scope.graph_revision, graph.scope.state), (self.main.id, 1, "partial"))
        self.assertTrue(graph.truncated)
        login = next(node for node in graph.nodes if node.name == "login")
        helper = next(node for node in graph.nodes if node.name == "helper")
        self.assertEqual(login.evidence.span.start_line, 4)
        self.assertEqual(login.evidence.span.end_line, 5)
        self.assertEqual(login.columns.start_utf8, 0)
        self.assertEqual(login.evidence.content_hash, sha256(CODE.encode()).hexdigest())
        self.assertNotIn("dirty_uncommitted", {node.name for node in graph.nodes})
        self.assertEqual((self.root / SOURCE).read_text(), "def dirty_uncommitted():\n    pass\n")
        known = next(edge for edge in graph.edges if edge.kind == "call" and edge.name == "helper")
        dynamic = next(edge for edge in graph.edges if edge.kind == "call" and edge.name == "<dynamic>")
        self.assertEqual((known.source_id, known.target_id, known.resolution), (login.id, helper.id, "heuristic"))
        self.assertEqual((dynamic.target_id, dynamic.resolution), (None, "unresolved"))
        self.assertEqual(known.evidence.span.start_line, 5)
        self.assertGreater(known.columns.start_utf8, 0)
        imported = next(edge for edge in graph.edges if edge.kind == "import" and edge.name == "./chart")
        chart_file = next(node for node in graph.nodes if node.kind == "file" and node.path == "web/chart.ts")
        rendered = next(edge for edge in graph.edges if edge.kind == "render" and edge.name == "Child")
        child = next(node for node in graph.nodes if node.name == "Child")
        self.assertEqual((imported.target_id, imported.resolution), (chart_file.id, "heuristic"))
        self.assertEqual((rendered.target_id, rendered.evidence.span.start_line), (child.id, 3))

        reopened = GraphService(Database(self.path), ProjectService(Database(self.path)))
        self.assertEqual(reopened.get(self.project.id, request), graph)
        with self.database.read(self.project.id) as repos:
            facts = repos.graph.for_snapshot(self.main.id)
            self.assertEqual(len(facts), len(graph.nodes) + len(graph.edges))
            self.assertTrue(all(fact.layer == GraphLayer.STRUCTURAL and fact.revision == 1 for fact in facts))
            self.assertTrue(all(repos.evidence.get(fact.evidence_ids[0]).snapshot_id == self.main.id for fact in facts))
            self.assertEqual([event.kind for event in repos.events.after()], ["graph.index.changed"])

    def test_two_refs_keep_stable_entities_and_distinct_evidence(self):
        base = self.graph.index(self.project.id, self.request(self.main))
        branch = self.graph.index(self.project.id, self.request(self.feature))
        self.assertNotIn("branch_only", {node.name for node in base.nodes})
        self.assertIn("branch_only", {node.name for node in branch.nodes})
        base_helper = next(node for node in base.nodes if node.name == "helper")
        branch_helper = next(node for node in branch.nodes if node.name == "helper")
        self.assertEqual(base_helper.id, branch_helper.id)
        self.assertNotEqual(base_helper.evidence.id, branch_helper.evidence.id)
        self.assertEqual((base_helper.evidence.snapshot_id, branch_helper.evidence.snapshot_id),
                         (self.main.id, self.feature.id))
        for project, request in (
            (self.project.id, self.request(self.main).model_copy(update={"snapshot_id": self.feature.id})),
            (self.project.id, self.request(self.main).model_copy(update={"commit_sha": self.feature.commit_sha})),
            (uuid4(), self.request(self.main)),
        ):
            with self.assertRaises(ProjectError):
                self.graph.get(project, request)

    def test_repeated_and_concurrent_publications_share_one_revision(self):
        request = self.request(self.main)
        with ThreadPoolExecutor(max_workers=2) as executor:
            left, right = executor.map(lambda _: self.graph.index(self.project.id, request), range(2))
        self.assertEqual(left, right)
        self.assertEqual(left.scope.graph_revision, 1)
        with patch("app.knowledge.graph.StructuralIndexer") as indexer:
            self.assertEqual(self.graph.index(self.project.id, request), left)
            indexer.assert_not_called()
        with self.database.read(self.project.id) as repos:
            self.assertEqual(len(repos.events.after()), 1)

    def test_ref_move_before_commit_rolls_back_all_writes(self):
        original = self.request(self.feature)

        def advance(repos, scope, graph):
            _write(repos, scope, graph)
            self.git("branch", "--force", "feature", "main")

        with patch("app.knowledge.graph._write", side_effect=advance):
            with self.assertRaisesRegex(ProjectError, "snapshot changed"):
                self.graph.index(self.project.id, original)
        with self.database.read(self.project.id) as repos:
            self.assertIsNone(repos.snapshots.get(self.feature.id))
            self.assertEqual(repos.graph.for_snapshot(self.feature.id), [])
            self.assertEqual(repos.evidence.for_snapshot(self.feature.id), [])
            self.assertEqual(repos.entities.list(), [])
            self.assertEqual(repos.events.after(), [])
        fresh = self.projects.branches(self.project.id).snapshots[1]
        self.assertNotEqual(fresh.id, self.feature.id)
        graph = self.graph.index(self.project.id, self.request(fresh))
        self.assertNotIn("branch_only", {node.name for node in graph.nodes})

    def test_string_labels_are_redacted_without_losing_source_location(self):
        fixture_credential = "ghp_" + "a" * 30
        self.write("test.spec.ts", f'test("{fixture_credential}", () => true);\n')
        self.git("add", "--all")
        self.git("commit", "-m", "Add redaction fixture")
        current = self.projects.branches(self.project.id).snapshots[0]
        graph = self.graph.index(self.project.id, self.request(current))
        self.assertNotIn(fixture_credential, graph.model_dump_json())
        test = next(node for node in graph.nodes if node.kind == "test")
        self.assertEqual(test.evidence.span.start_line, 1)
        self.assertEqual(test.evidence.span.path, "test.spec.ts")

    def test_routes_publish_authenticated_graph_contract(self):
        schema = contract_openapi()
        path = "/api/v1/projects/{project_id}/knowledge/graph"
        self.assertIn(path, schema["paths"])
        self.assertIn(path + "/index", schema["paths"])
        self.assertIn("GraphView", schema["components"]["schemas"])
        with patch.dict(os.environ, {"GRAPHSYNC_API_TOKEN": TOKEN}), patch.object(
            app.state, "graph_service", self.graph, create=True,
        ):
            self.assertEqual(asyncio.run(self.fetch("GET", token=None))[0], 401)
            self.assertEqual(asyncio.run(self.fetch("GET", token=TOKEN))[1]["scope"]["state"], "pending")
            status, body = asyncio.run(self.fetch("POST", token=TOKEN))
        self.assertEqual(status, 200, body)
        self.assertEqual(body["scope"]["id"], str(self.main.id))
        self.assertTrue(body["nodes"])

    def test_authenticated_operator_decision_routes(self):
        with patch.dict(os.environ, {"GRAPHSYNC_API_TOKEN": TOKEN}), patch.object(
            app.state, "database", self.database, create=True,
        ):
            def call(action, token=TOKEN, **fields):
                return asyncio.run(self.fetch("POST", token=token, action=action, fields=fields))
            proposal = dict(topic="Billing currency", text="Use INR.")
            self.assertEqual(call("decide", None, **proposal)[0], 401)
            self.assertEqual(call("decide", "bad", **proposal)[0], 403)
            self.assertEqual(call("decide", visibility="unrestricted", **proposal)[0], 422)
            self.assertEqual(call("facts")[1]["facts"], [])
            status, approved = call("decide", **proposal)
            self.assertEqual(status, 200)
            self.assertEqual(approved["facts"][0]["visibility"], "revision")
            self.assertEqual(call("facts")[1], approved)
            self.assertEqual(call("decide", **proposal)[0], 409)

    async def fetch(self, method: str, *, token, action="index", fields=None):
        headers = []
        if token:
            headers.append((b"authorization", f"Bearer {token}".encode()))
        path = f"/api/v1/projects/{self.project.id}/knowledge/graph"
        query = {"snapshot": self.main.id, "ref": self.main.ref, "commit": self.main.commit_sha}
        body = b""
        if method == "POST":
            path += "/" + action
            query = {}
            body = json.dumps({**self.request(self.main).model_dump(mode="json"), **(fields or {})}).encode()
            headers.append((b"content-type", b"application/json"))
        messages = []

        async def receive():
            return {"type": "http.request", "body": body}

        async def send(message):
            messages.append(message)

        await app({
            "type": "http", "method": method, "path": path, "headers": headers,
            "query_string": urlencode(query).encode(), "scheme": "http", "http_version": "1.1",
            "client": ("127.0.0.1", 4567), "server": ("127.0.0.1", 8000),
        }, receive, send)
        return messages[0]["status"], json.loads(messages[1]["body"])
