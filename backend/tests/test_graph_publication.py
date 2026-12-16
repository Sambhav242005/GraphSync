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
        from app.knowledge.decisions import FactService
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
        from app.knowledge.decisions import Decision, FactService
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

    def test_compare_returns_only_explicit_changes_to_contracts_and_intent(self):
        from app.knowledge.architecture import ArchitectureService, ArchitectureRequest
        from app.knowledge.decisions import Decision, FactService
        service = ArchitectureService(self.database)
        self.write(SOURCE, "def login(name): return name\n")
        self.git("commit", "-am", "New signature")
        head = self.projects.branches(self.project.id).snapshots[0]
        for ref, text in [(head, "Use a passkey."), (self.feature, "Retain secrets in the vault.")]:
            FactService(self.database).decide(self.project.id, Decision(**self.request(ref).model_dump(),
                topic="Sign in", text=text))
        here = service.view(self.project.id, ArchitectureRequest(**self.request(head).model_dump()))
        self.assertIsNone(here.comparison)
        both = service.view(self.project.id, ArchitectureRequest(**self.request(head).model_dump(),
                            compare=self.request(self.feature)))
        self.assertEqual(both.units, here.units)
        change, = both.comparison.intent
        self.assertEqual((change.topic, change.here, change.there),
                         ("Sign in", ("Use a passkey.",), ("Retain secrets in the vault.",)))
        self.assertTrue(any("login(name)" in v for v in both.comparison.contracts[0].here))
        self.assertFalse(any("login(name)" in v for v in both.comparison.contracts[0].there))

    def test_scoped_queries_only_see_public_projections_and_refuse_unsafe_statements(self):
        from app.knowledge.queries import ReadQuery, QueryService
        service = QueryService(self.database)
        def run(text, snapshot=None):
            request = self.request(snapshot or self.main)
            return service.query(self.project.id, ReadQuery(**request.model_dump(), sql=text))
        result = run("SELECT kind,COUNT(*) AS n FROM symbols GROUP BY kind ORDER BY n DESC")
        self.assertEqual(result.columns, ("kind", "n"))
        self.assertIn(("file", 3), result.rows)
        self.assertEqual(result.scope.id, self.main.id)
        self.assertFalse(run("select path from features where path like '%feature%'").rows)
        feature = run("select path from features where path like '%feature%'", self.feature)
        self.assertEqual(feature.rows, (("src/feature.py",),))
        values = run("select a.name,b.path from symbols a cross join symbols b cross join symbols c")
        self.assertTrue(values.truncated)
        self.assertLessEqual(len(values.rows), 100)
        for query in ("DELETE FROM symbols", "UPDATE facts SET status='verified'", "pragma database_list",
                      "select * from main.projects", "select * from sqlite_master", "select * from worker_checkpoints",
                      "select load_extension('foo')", "select readfile('x')", "select randomblob(5000000)",
                      "select 1; attach database 'bad' as other", "select * from pragma_table_info('symbols')",
                      "EXPLAIN SELECT * FROM symbols", "select * from symbols; drop table symbols",
                      "select count(*) from symbols a, symbols b, symbols c, symbols d, symbols e, symbols f",
                      "select 1e999", "select x'0102'"):
            with self.subTest(query=query), self.assertRaises(ProjectError):
                run(query)
        self.assertEqual(run("SELECT count(*) FROM symbols WHERE kind='file'").rows, ((3,),))
        self.assertFalse((self.root / "bad").exists())

    def test_structural_refresh_invalidates_removed_architecture_before_it_is_requested(self):
        from app.knowledge.architecture import ArchitectureService, ArchitectureRequest
        service = ArchitectureService(self.database)
        saved = service.view(self.project.id, ArchitectureRequest(**self.request(self.main).model_dump()))
        self.assertTrue(saved.units)
        self.git("rm", SOURCE, "web/chart.ts", "web/view.jsx")
        self.git("commit", "-m", "Retire all code")
        head = self.projects.branches(self.project.id).snapshots[0]
        self.graph.index(self.project.id, self.request(head))
        with self.database.read(self.project.id) as repos:
            changed, = (e for e in repos.events.after() if e.kind == "semantic.invalidated")
            self.assertEqual(changed.snapshot_id, head.id)
            self.assertEqual(set(changed.payload["paths"]), {u.path for u in saved.units})
        empty = service.view(self.project.id, ArchitectureRequest(**self.request(head).model_dump()))
        self.assertFalse(empty.units)

    def test_saved_architecture_reads_previous_source_without_edit_or_cross_branch_access(self):
        from app.knowledge.architecture import ArchitectureService, ArchitectureRequest
        from app.knowledge.source_edit import GraphSourceService
        service = ArchitectureService(self.database)
        old = service.view(self.project.id, ArchitectureRequest(**self.request(self.main).model_dump()))
        auth = next(u for u in old.units if u.path == SOURCE)
        helper = next(s for s in auth.symbols if s.name == "helper")
        self.write(SOURCE, "def new_name(): return 100\n")
        self.git("commit", "-am", "Rename")
        head = self.projects.branches(self.project.id).snapshots[0]
        sources = GraphSourceService(self.database, self.graph)
        old_view = sources.citation(self.project.id, self.request(head), helper.evidence_id, old.scope.id)
        self.assertIn("return 42", old_view.text)
        self.assertFalse(old_view.editable)
        with self.assertRaises(ProjectError):
            sources.citation(self.project.id, self.request(self.feature), helper.evidence_id, old.scope.id)
        with self.assertRaises(ProjectError):
            sources.citation(self.project.id, self.request(head), helper.evidence_id, None)
        with self.assertRaises(ProjectError):
            sources.get(self.project.id, self.request(self.main), helper.evidence_id)

    def test_semantic_refresh_reuses_unchanged_files_and_follows_transitive_imports(self):
        from app.knowledge.architecture import ArchitectureService, ArchitectureRequest
        from app.ingestion.indexer import StructuralIndexer
        service = ArchitectureService(self.database)
        def current():
            head = self.projects.branches(self.project.id).snapshots[0]
            return ArchitectureRequest(**self.request(head).model_dump())
        self.write("web/chart.ts", 'export function chart(count: number) { if (!count) throw new Error("bad"); return count; }')
        self.write("web/root.js", 'import {View} from "./view"; export function root() { return View(); }')
        self.write(SOURCE, 'def helper(value):\n    if not value:\n        raise ValueError("empty")\n    return value\n\ndef login(name):\n    return helper(name)\n')
        self.git("add", "--all")
        self.git("commit", "-m", "Flows")
        old = current()
        view = service.view(self.project.id, old)
        units = {u.path: u for u in view.units}
        self.assertEqual(set(units), {SOURCE, "web/chart.ts", "web/view.jsx", "web/root.js"})
        self.assertEqual({g.directory for g in view.systems}, {"src", "web"})
        auth = units[SOURCE]
        self.assertIn("helper", " ".join(auth.steps))
        self.assertIn("ValueError", " ".join(auth.failure_paths))
        self.assertIn("name", auth.inputs)
        self.assertTrue(auth.outputs)
        self.assertIn("Error", " ".join(units["web/chart.ts"].failure_paths))
        self.assertIn("count", units["web/chart.ts"].inputs)
        self.assertNotIn("bad", str(units["web/chart.ts"].failure_paths))
        self.assertTrue(all(u.status == "inferred" and not u.reused_from for u in view.units))
        with self.database.read(self.project.id) as repos:
            self.assertTrue(all(repos.evidence.get(e).snapshot_id == old.snapshot_id
                                for u in view.units for e in u.evidence_ids))
            self.assertEqual(set(repos.graph.dependents(old.snapshot_id, "web/chart.ts")),
                             {"web/view.jsx", "web/root.js"})
        self.write("web/chart.ts", 'export function chart() { return 42; }')
        self.git("commit", "-am", "Simplify chart")
        new = current()
        parsed = []
        parse = StructuralIndexer._parse
        def track(indexer, path, *args):
            parsed.append(path)
            return parse(indexer, path, *args)
        with patch.object(StructuralIndexer, "_parse", track):
            changed = service.view(self.project.id, new.model_copy(update={"compare": self.request(self.feature)}))
        self.assertEqual(parsed.count("web/chart.ts"), 2)  # main change and first feature index
        self.assertEqual(parsed.count(SOURCE), 1)
        self.assertNotIn("branch_only", str(changed.units))
        self.assertIn("src/feature.py", changed.comparison.only_there)
        self.assertEqual([u.path for u in changed.units if u.reused_from], [SOURCE])
        self.assertIn(old.snapshot_id, {s.id for s in changed.history})
        self.assertFalse(next(u for u in changed.units if u.path == "web/chart.ts").failure_paths)
        self.assertEqual({u.path for u in changed.units if u.digest != units[u.path].digest},
                         {"web/chart.ts", "web/view.jsx", "web/root.js"})
        with self.database.read(self.project.id) as repos:
            self.assertTrue(all(repos.evidence.get(e).snapshot_id == new.snapshot_id
                                for u in changed.units for e in u.evidence_ids))
            self.assertTrue(any(e.kind == "semantic.invalidated" for e in repos.events.after()))
        with patch.object(StructuralIndexer, "_parse", side_effect=AssertionError("cached read")):
            previous = service.view(self.project.id, new.model_copy(update={"as_of": old.snapshot_id}))
            self.assertEqual(previous.units, view.units)
        with self.assertRaises(ProjectError):
            service.view(self.project.id, new.model_copy(update={"as_of": self.feature.id}))
        with self.assertRaises(ProjectError):
            service.view(self.project.id, old)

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

    def test_workspace_projects_cited_units_from_cached_index_without_crossing_branches(self):
        from app.knowledge.facts import FactsService, FactScope
        from app.knowledge.retrieval import build_living_architecture
        self.write("tests/behavior.test.js", 'test("filters tasks by date", () => {});\n')
        self.git("add", "--all")
        self.git("commit", "-m", "Add behavior coverage")
        head = next(s for s in self.projects.branches(self.project.id).snapshots if s.ref == MAIN)
        service = FactsService(self.database, self.projects)
        project = self.project.id
        scope = FactScope(snapshot_id=head.id, ref=head.ref, commit_sha=head.commit_sha)
        request = self.request(head)
        indexed = self.graph.index(project, request)
        self.assertEqual(service.view(project, scope).state, "pending")
        for _ in range(2):
            self.assertEqual(self.graph.publish_workspace(project, request), indexed)
            view = build_living_architecture(service, project, scope)
            self.assertTrue(view.system.evidence)
            self.assertEqual(len(view.code), len(indexed.nodes))
            self.assertTrue(all(unit.evidence[0].path for unit in view.code))
            self.assertEqual([(feature.title, feature.status) for feature in view.features],
                             [("filters tasks by date", "inferred")])
            self.assertEqual(view.features[0].evidence[0].path, "tests/behavior.test.js")
        other = FactScope(ref=self.feature.ref, commit_sha=self.feature.commit_sha, snapshot_id=self.feature.id)
        self.assertFalse(service.view(project, other).units)
        second = self.graph.publish_workspace(project, self.request(self.feature))
        other_view = build_living_architecture(service, project, other)
        self.assertEqual(len(other_view.code), len(second.nodes))
        self.assertTrue(all(unit.evidence[0].path for unit in other_view.code))
        self.assertFalse({unit.id for unit in view.code} & {unit.id for unit in other_view.code})
        self.assertFalse(other_view.features)
        self.assertNotIn("branch_only", str(view))
        self.assertIn("branch_only", str(other_view))
        with self.assertRaises(ProjectError):
            self.graph.publish_workspace(project, self.request(self.main))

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
