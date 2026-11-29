"""Offline acceptance for living architecture, scoped SQL, manifests and retrieval."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4, uuid5

from app.api.sql_api import (
    MAX_ROWS, SqlQuery, sql_query, sql_views,
)
from app.contracts.domain import Snapshot, SourceSpan
from app.db import Database
from app.knowledge.ask_types import AnswerEvidence, KnowledgeAnswer
from app.knowledge.facts import (
    FactLayer, FactScope, FactsService, FactState, GraphFact, SemanticUnit, UnitKind, UnitState,
)
from app.knowledge.manifests import ContextRecord, ManifestService
from app.knowledge.retrieval import (
    RetrievalRequest, RetrievalRouter, build_living_architecture, compare_branches,
)
from app.projects.models import ProjectRegistration
from app.projects.service import ProjectError, ProjectService
from test_facts import git, migrate  # reuse the offline Git fixture


MAIN = "refs/heads/main"
FEATURE = "refs/heads/feature"


class CompletionTest(TestCase):
    def setUp(self) -> None:
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.folder / "repo"
        self.root.mkdir()
        git(self.root, "init", "-b", "main")
        self.write("src/login.py", "def login():\n    return 1\n")
        git(self.root, "add", "--all")
        git(self.root, "commit", "-m", "Initial commit")
        self.main_commit = git(self.root, "rev-parse", "HEAD")
        git(self.root, "branch", "feature")
        git(self.root, "checkout", "feature")
        self.write("src/branch_only.py", "def branch_only():\n    return True\n")
        git(self.root, "add", "--all")
        git(self.root, "commit", "-m", "Feature only")
        self.feature_commit = git(self.root, "rev-parse", "HEAD")
        git(self.root, "checkout", "main")

        self.database = Database(self.folder / "state.sqlite3")
        migrate(self.database)
        self.projects = ProjectService(self.database)
        self.project = self.projects.register(ProjectRegistration(
            repo_root=str(self.root), integration_ref=MAIN, goal="Verify living knowledge.",
        )).project
        self.facts = FactsService(self.database, self.projects)
        self.manifests = ManifestService(self.database)
        self.main_scope = FactScope(ref=MAIN, commit_sha=self.main_commit)
        self.feature_scope = FactScope(ref=FEATURE, commit_sha=self.feature_commit)
        self.main_fact = self._publish(self.main_scope, "login", "src/login.py")
        self.main_unit = self._publish_unit(self.main_scope, "Sign-in flow", "login")
        self.feature_fact = self._publish(self.feature_scope, "branch_only", "src/branch_only.py")
        self.feature_unit = self._publish_unit(self.feature_scope, "Branch-only flow", "branch_only")
        self.request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
            database=self.database, project_service=self.projects, facts_service=self.facts,
            manifest_service=self.manifests,
        )))

    def tearDown(self) -> None:
        # Avoid keeping a schema-cache entry alive across temporary databases.
        from app.knowledge import manifests as manifest_module
        manifest_module._ENSURED.discard(id(self.database))

    def write(self, path: str, content: str) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def _publish(self, scope: FactScope, subject: str, path: str) -> GraphFact:
        fact = GraphFact(
            id=uuid5(self.project.id, f"fact:{scope.ref}:{scope.commit_sha}:{subject}"),
            project_id=self.project.id, ref=scope.ref, commit_sha=scope.commit_sha,
            layer=FactLayer.STRUCTURAL, subject_id=subject, predicate="defines",
            value={"name": subject, "path": path}, status=FactState.OBSERVED,
            span=SourceSpan(path=path, start_line=1, end_line=2),
            source_hash="c" * 64, dependency_ids=(f"path:{path}",),
        )
        self.facts.publish(self.project.id, scope, (fact,))
        return fact

    def _publish_unit(self, scope: FactScope, title: str, anchor: str, *,
                      status: UnitState = UnitState.OBSERVED) -> SemanticUnit:
        unit = SemanticUnit(
            id=uuid5(self.project.id, f"unit:{scope.ref}:{scope.commit_sha}:{title}"),
            project_id=self.project.id, ref=scope.ref, commit_sha=scope.commit_sha,
            kind=UnitKind.FEATURE, title=title, summary=f"{title} uses {anchor}.",
            flow=(anchor,), evidence_ids=(self._fact_id(scope, anchor),),
            dependency_ids=(f"path:{anchor}",), status=status,
        )
        self.facts.publish(self.project.id, scope, (), (unit,))
        return unit

    def _fact_id(self, scope: FactScope, subject: str):
        return uuid5(self.project.id, f"fact:{scope.ref}:{scope.commit_sha}:{subject}")

    def test_architecture_is_branch_bound_with_evidence_and_revision_history(self):
        main = build_living_architecture(self.facts, self.project.id, self.main_scope)
        feature = build_living_architecture(self.facts, self.project.id, self.feature_scope)
        self.assertEqual((main.ref, main.commit_sha), (MAIN, self.main_commit))
        self.assertEqual([unit.title for unit in main.features], ["Sign-in flow"])
        self.assertEqual([unit.title for unit in feature.features], ["Branch-only flow"])
        self.assertNotIn("branch_only", " ".join(record.path or "" for record in main.features[0].evidence))
        self.assertEqual(main.features[0].evidence[0].path, "src/login.py")
        self.assertEqual(main.features[0].evidence[0].lines, "Lines 1–2")
        from app.knowledge.retrieval import architecture_history
        history = architecture_history(self.facts, self.project.id, MAIN, (str(self.main_unit.id),))
        self.assertGreaterEqual(len(history.entries), 1)
        self.assertEqual(history.entries[0].status, UnitState.OBSERVED.value)

        stale_scope = self.main_scope
        self.facts.publish(self.project.id, stale_scope, (), (
            self.main_unit.model_copy(update={"version": self.main_unit.version + 1,
                                              "status": UnitState.STALE}),
        ))
        stale = build_living_architecture(self.facts, self.project.id, stale_scope)
        self.assertEqual(stale.state, "stale")
        self.assertTrue(stale.features[0].stale)

        comparison = compare_branches(self.facts, self.project.id, self.main_scope, self.feature_scope)
        self.assertIn(str(self.feature_unit.id), comparison.proposal_only)
        self.assertEqual(comparison.target_ref, FEATURE)
        self.assertNotIn(str(self.feature_unit.id), [unit.id for unit in main.features])

    def test_sql_reads_one_scope_and_denies_mutation_attach_paths_and_writes(self):
        views = sql_views()
        self.assertIn("facts", [view.name for view in views])
        result = sql_query(self.project.id, SqlQuery(view="facts", ref=MAIN,
                                                     commit=self.main_commit), self.request)
        self.assertEqual(result.view, "facts")
        self.assertGreaterEqual(result.row_count, 1)
        self.assertTrue(all(row[0] == MAIN for row in result.rows))
        other = sql_query(self.project.id, SqlQuery(view="facts", ref=FEATURE,
                                                    commit=self.main_commit), self.request)
        self.assertEqual(other.row_count, 0)

        denials = [
            (SqlQuery(view="facts", statement="DROP TABLE graph_facts"), "sql_statement_denied"),
            (SqlQuery(view="facts", statement="ATTACH DATABASE '/tmp/x' AS x"), "sql_statement_denied"),
            (SqlQuery(view="facts", path="../secrets.env"), "sql_arbitrary_path"),
            (SqlQuery(view="facts", subject="x'; DELETE FROM graph_facts; --"), "sql_denied"),
            (SqlQuery(view="facts", subject="a../b"), "sql_denied"),
            (SqlQuery(view="facts", limit=MAX_ROWS + 1), "sql_limit_exceeded"),
        ]
        for query, code in denials:
            with self.subTest(code=code):
                with self.assertRaises(ProjectError) as denied:
                    sql_query(self.project.id, query, self.request)
                self.assertEqual(denied.exception.code, code)
                self.assertEqual(denied.exception.status, 403 if code != "sql_limit_exceeded" else 422)
        with self.assertRaises(ProjectError) as unknown:
            sql_query(self.project.id, SqlQuery(view="sqlite_master"), self.request)
        self.assertEqual(unknown.exception.code, "sql_view_denied")
        self.assertEqual(sql_query(self.project.id, SqlQuery(view="units", status="reviewed"),
                                   self.request).row_count, 0)

    def test_manifest_delta_delivery_and_ack_are_honest_and_branch_scoped(self):
        self.manifests.subscribe(self.project.id, "worker-main", self.main_scope)
        self.manifests.subscribe(self.project.id, "worker-feature", self.feature_scope)
        records = (ContextRecord(
            id=str(self.main_unit.id), kind="feature", title=self.main_unit.title,
            text=self.main_unit.summary, status="observed", ref=MAIN, commit_sha=self.main_commit,
        ),)
        first = self.manifests.invalidate(self.project.id, self.main_scope, records)
        self.assertEqual(first.version, 1)
        pending = self.manifests.state(self.project.id, "worker-main")
        self.assertTrue(pending.pending)
        self.assertFalse(pending.delivered)
        self.assertEqual(pending.delta.to_version, 1)
        unaffected = self.manifests.state(self.project.id, "worker-feature")
        self.assertFalse(unaffected.pending)
        self.assertEqual(unaffected.subscription.latest_version, 0)

        delivered = self.manifests.next_turn(self.project.id, "worker-main")
        self.assertEqual(delivered.subscription.state, "delivered")
        self.assertFalse(delivered.pending)
        self.assertTrue(delivered.delivered)
        self.assertFalse(delivered.acked)
        with self.assertRaises(ProjectError) as early:
            self.manifests.ack(self.project.id, "worker-main", 2)
        self.assertEqual(early.exception.code, "ack_stale")
        acked = self.manifests.ack(self.project.id, "worker-main", 1)
        self.assertTrue(acked.acked)
        self.assertEqual(acked.subscription.state, "acked")

        second_records = records + (ContextRecord(
            id=str(self.main_fact.id), kind="code", title="login", text="Observed login definition",
            status="observed", ref=MAIN, commit_sha=self.main_commit,
        ),)
        second = self.manifests.invalidate(self.project.id, self.main_scope, second_records)
        self.assertEqual(second.version, 2)
        delta = self.manifests.pending(self.project.id, "worker-main")
        self.assertEqual(len(delta), 1)
        self.assertEqual((delta[0].from_version, delta[0].to_version), (1, 2))
        self.assertIn(str(self.main_fact.id), delta[0].added)
        self.assertFalse(self.manifests.pending(self.project.id, "worker-feature"))

    def test_retrieval_shares_evidence_and_abstains_without_an_answer(self):
        request = RetrievalRequest(question="What handles login?", ref=MAIN,
                                   commit_sha=self.main_commit)
        abstained = RetrievalRouter(self.facts).run(self.project.id, request)
        self.assertTrue(abstained.unresolved)
        self.assertIsNotNone(abstained.abstention_reason)
        self.assertEqual(abstained.answer_source, "local")
        self.assertTrue(any(record.source in {"facts", "units"} for record in abstained.records))
        self.assertTrue(all(record.ref == MAIN for record in abstained.records))

        scope = FactScope(ref=MAIN, commit_sha=self.main_commit)
        snapshot = Snapshot(id=scope.identity(self.project.id), project_id=self.project.id,
                            ref=MAIN, commit_sha=self.main_commit, state="ready")
        evidence = AnswerEvidence(id=str(self.main_fact.id), source="code", title="login",
                                  text="defines login at src/login.py", path="src/login.py", line=1)
        answer = KnowledgeAnswer(scope=snapshot, mode="routed",
                                 answer="Login is defined in src/login.py [E1].",
                                 evidence=(evidence,), unresolved=False, trace=(),
                                 elapsed_ms=1, cache_state="offline")
        answered = RetrievalRouter(self.facts, answerer=lambda _project, _ask: answer).run(
            self.project.id, request,
        )
        self.assertFalse(answered.unresolved)
        self.assertEqual(answered.answer_source, "ask")
        self.assertIn(str(self.main_fact.id), answered.sources)
        self.assertTrue(any(record.source == "ask" for record in answered.records))

        unresolved_answer = answer.model_copy(update={"unresolved": True})
        abstained_again = RetrievalRouter(self.facts, answerer=lambda _project, _ask: unresolved_answer).run(
            self.project.id, request,
        )
        self.assertTrue(abstained_again.unresolved)
        self.assertIsNotNone(abstained_again.abstention_reason)

        foreign = request.model_copy(update={"snapshot_id": uuid4()})
        with self.assertRaises(ProjectError) as mismatch:
            RetrievalRouter(self.facts).run(self.project.id, foreign)
        self.assertEqual(mismatch.exception.code, "snapshot_changed")
