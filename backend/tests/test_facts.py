"""Offline acceptance for branch-scoped facts, invalidation and semantic units."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4, uuid5

from fastapi.security import HTTPAuthorizationCredentials

from app.api.facts_api import get_fact_history, get_facts, invalidate_facts, review_fact
from app.api.projects import authenticate
from app.contracts.domain import SourceSpan
from app.db import Database, database as database_module
from app.db.database import MIGRATIONS
from app.knowledge.facts import (
    FactLayer, FactScope, FactsService, FactsStore, FactState, GraphFact, ReviewFact, SemanticUnit, UnitState,
)
from app.knowledge.history_git import HistoryGit
from app.knowledge.history_types import MapItem, MapView
from app.knowledge.incremental import InvalidateRequest, StaleJobError
from app.knowledge.semantic_store import SemanticStore
from app.projects.models import ProjectRegistration
from app.projects.service import ProjectError, ProjectService
from test_indexer import git

MAIN = "refs/heads/main"
FEATURE = "refs/heads/feature"
OVERLAY = "refs/heads/overlay"
TOKEN = "facts-test-token"
FACTS_MIGRATION = Path(database_module.__file__).with_name("migrations") / "012_facts.sql"


def migrate(database: Database) -> None:
    """Apply 012 in this worktree until the lead adds it to the shared runner."""
    extra = (FACTS_MIGRATION,) if FACTS_MIGRATION not in MIGRATIONS else ()
    with patch.object(database_module, "MIGRATIONS", MIGRATIONS + extra):
        database.migrate()


class FakeProvider:
    """Deterministic offline extraction stand-in with a recorded model identity."""

    def __init__(self, *, respond: bool = True) -> None:
        self.model_tag = "fake-extractor:latest"
        self.model_digest = "e" * 64
        self.respond = respond
        self.calls = 0

    def structured(self, instructions: str, data: dict, schema: dict, *, max_tokens: int = 192):
        self.calls += 1
        if not self.respond:
            return SimpleNamespace(value={}, model=self.model_tag)
        symbols = data.get("symbols") or []
        if not symbols:
            return SimpleNamespace(value={}, model=self.model_tag)
        return SimpleNamespace(value={
            "anchor": symbols[0]["id"], "name": "Grounded sign-in",
            "description": "Routes sign-in through the cited code symbol.",
        }, model=self.model_tag)


class FactsTest(TestCase):
    def setUp(self) -> None:
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.folder / "repo"
        self.root.mkdir()
        git(self.root, "init", "-b", "main")
        self.write("src/core.py", "def login():\n    return 1\n")
        self.write("src/consumer.py", "from .core import login\n\ndef serve():\n    return login()\n")
        git(self.root, "add", "--all")
        git(self.root, "commit", "-m", "Initial source")
        self.first = git(self.root, "rev-parse", "HEAD")
        self.write("src/core.py", "def login():\n    return 2\n")
        git(self.root, "add", "--all")
        git(self.root, "commit", "-m", "Change core")
        self.second = git(self.root, "rev-parse", "HEAD")
        git(self.root, "branch", "feature")
        git(self.root, "checkout", "feature")
        self.write("src/feature.py", "def branch_only():\n    return True\n")
        git(self.root, "add", "--all")
        git(self.root, "commit", "-m", "Feature only")
        self.feature_commit = git(self.root, "rev-parse", "HEAD")
        git(self.root, "checkout", "main")

        self.database = Database(self.folder / "state.sqlite3")
        migrate(self.database)
        migrate(self.database)  # additive migration is safe to reapply
        self.projects = ProjectService(self.database)
        self.project = self.projects.register(ProjectRegistration(
            repo_root=str(self.root), integration_ref=MAIN, goal="Verify branch-scoped facts.",
        )).project
        self.provider = FakeProvider()
        self.service = FactsService(
            self.database, self.projects, provider_factory=lambda: self.provider,
        )

    def write(self, path: str, content: str, *, root: Path | None = None) -> None:
        target = (root or self.root) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def scope(self, ref: str, commit: str, *, overlay: str | None = None,
              generation: int | None = None) -> FactScope:
        return FactScope(
            ref=ref, commit_sha=commit, overlay_hash=overlay, overlay_generation=generation,
        )

    def fact(self, scope: FactScope, subject: str, value: dict, *, path: str = "src/core.py",
             layer: FactLayer = FactLayer.STRUCTURAL, dependencies: tuple[str, ...] = ()) -> GraphFact:
        return GraphFact(
            id=uuid5(self.project.id, f"test-fact:{scope.ref}:{scope.commit_sha}:{subject}"),
            project_id=self.project.id, ref=scope.ref, commit_sha=scope.commit_sha,
            overlay_hash=scope.overlay_hash, overlay_generation=scope.overlay_generation,
            layer=layer, subject_id=subject, predicate="defines", value=value,
            status=FactState.OBSERVED,
            span=SourceSpan(path=path, start_line=1, end_line=2),
            source_hash="b" * 64, dependency_ids=dependencies,
        )

    def publish_code(self, scope: FactScope, subject: str = "login", path: str = "src/core.py",
                     dependencies: tuple[str, ...] = ("path:src/core.py",)) -> GraphFact:
        fact = self.fact(scope, subject, {"name": subject, "path": path}, path=path, dependencies=dependencies)
        self.service.publish(self.project.id, scope, (fact,))
        return fact

    def test_effective_view_is_scoped_and_historical_commit_is_stable(self):
        old, current = self.scope(MAIN, self.first), self.scope(MAIN, self.second)
        feature = self.scope(FEATURE, self.feature_commit)
        self.service.publish(self.project.id, old, (self.fact(old, "login", {"revision": 1}),))
        self.service.publish(self.project.id, current, (self.fact(current, "login", {"revision": 2}),))
        self.service.publish(self.project.id, feature, (self.fact(feature, "login", {"revision": "feature"}),))

        self.assertEqual(next(iter(self.service.view(self.project.id, old).facts)).value, {"revision": 1})
        self.assertEqual(next(iter(self.service.view(self.project.id, current).facts)).value, {"revision": 2})
        self.assertEqual(next(iter(self.service.view(self.project.id, feature).facts)).value, {"revision": "feature"})
        self.assertEqual(len(self.service.view(self.project.id, old).facts), 1)
        self.assertEqual(len(self.service.view(self.project.id, feature).facts), 1)

        with self.assertRaises(ProjectError) as mismatch:
            self.service.view(self.project.id, current.model_copy(update={"snapshot_id": uuid4()}))
        self.assertEqual((mismatch.exception.code, mismatch.exception.status), ("snapshot_changed", 409))
        with self.assertRaises(ProjectError) as outside:
            self.service.view(self.project.id, self.scope(MAIN, self.feature_commit))
        self.assertEqual(outside.exception.status, 409)

    def test_review_supersedes_prior_version_and_records_history(self):
        scope = self.scope(MAIN, self.second)
        fact = self.publish_code(scope)
        reviewed = self.service.review(self.project.id, ReviewFact(
            ref=scope.ref, commit_sha=scope.commit_sha, fact_id=fact.id,
            expected_version=fact.version, status="reviewed", description="Approved by operator.",
        ))
        self.assertEqual(reviewed.id, fact.id)
        self.assertEqual((reviewed.status, reviewed.version), (FactState.REVIEWED, 2))
        self.assertIsNotNone(reviewed.supersedes_id)
        effective = self.service.view(self.project.id, scope).facts
        self.assertEqual(len(effective), 1)
        self.assertEqual((effective[0].id, effective[0].status, effective[0].version),
                         (fact.id, FactState.REVIEWED, 2))

        disputed = self.service.review(self.project.id, ReviewFact(
            ref=scope.ref, commit_sha=scope.commit_sha, fact_id=effective[0].id,
            expected_version=2, status="disputed",
        ))
        self.assertEqual((disputed.id, disputed.status, disputed.version),
                         (fact.id, FactState.DISPUTED, 3))
        history = self.service.history(self.project.id, MAIN, "login")
        self.assertEqual(len(history.entries), 3)
        self.assertEqual([entry.fact.version for entry in history.entries], [3, 2, 1])

        with self.assertRaises(ProjectError) as stale:
            self.service.review(self.project.id, ReviewFact(
                ref=scope.ref, commit_sha=scope.commit_sha, fact_id=fact.id,
                expected_version=1, status="reviewed",
            ))
        self.assertEqual((stale.exception.code, stale.exception.status), ("review_stale", 409))

    def test_commit_invalidation_tombstones_dependents_and_marks_units_stale(self):
        base = self.scope(MAIN, self.second)
        core = self.publish_code(base, "login", "src/core.py", ("path:src/core.py",))
        consumer = self.publish_code(base, "serve", "src/consumer.py",
                                     ("path:src/consumer.py", "path:src/core.py"))
        self.service.publish(self.project.id, base, (), (SemanticUnit(
            id=uuid5(core.id, "feature-unit"), project_id=self.project.id,
            ref=base.ref, commit_sha=base.commit_sha, kind="feature",
            title="Sign-in flow", summary="Uses the cited code facts.",
            evidence_ids=(consumer.id,), dependency_ids=(str(consumer.id),),
            status=UnitState.INFERRED,
        ),))
        self.service.publish(self.project.id, self.scope(FEATURE, self.feature_commit),
                             (self.fact(self.scope(FEATURE, self.feature_commit), "branch_only",
                                        {"name": "branch_only"}, path="src/feature.py"),))

        self.write("src/core.py", "def login():\n    return 3\n")
        git(self.root, "add", "--all")
        git(self.root, "commit", "-m", "Second core change")
        head = git(self.root, "rev-parse", "HEAD")
        result = self.service.invalidate(self.project.id, InvalidateRequest(
            ref=MAIN, commit_sha=head, expected_head=head, previous_commit=self.second,
        ))
        self.assertEqual(result.state, "applied")
        self.assertIn("src/core.py", result.changed_paths)
        self.assertIn("path:src/core.py", result.affected_dependencies)
        self.assertIn(core.id, result.tombstoned_facts)
        self.assertIn(consumer.id, result.tombstoned_facts)
        self.assertIn(uuid5(core.id, "feature-unit"), result.stale_units)
        self.assertEqual(self.service.view(self.project.id, base).facts, ())
        self.assertEqual(len(self.service.view(self.project.id, self.scope(FEATURE, self.feature_commit)).facts), 1)
        self.assertEqual(self.service.view(self.project.id, base).state, "stale")

    def test_overlay_invalidation_and_stale_generation_are_fenced(self):
        worktree = self.folder / "overlay-worktree"
        git(self.root, "worktree", "add", "-b", "overlay", str(worktree), self.second)
        git_overlay = HistoryGit(worktree)
        self.write("src/core.py", "def login():\n    return 3\n", root=worktree)
        captured = git_overlay.capture(OVERLAY, self.second)
        self.assertIsNotNone(captured)
        with self.database.transaction(self.project.id) as repos:
            generation = FactsStore(repos.connection, self.project.id).watch(OVERLAY, self.second, captured.digest)
        scope = self.scope(OVERLAY, self.second, overlay=captured.digest, generation=generation)
        fact = self.publish_code(scope)

        overlay_service = FactsService(
            self.database, self.projects, provider_factory=lambda: self.provider,
            git_factory=lambda _: git_overlay,
        )
        result = overlay_service.invalidate(self.project.id, InvalidateRequest(
            ref=OVERLAY, commit_sha=self.second, expected_head=self.second,
            overlay_hash=captured.digest, expected_generation=generation,
        ))
        self.assertEqual(result.state, "applied")
        self.assertIn(fact.id, result.tombstoned_facts)
        self.assertEqual(result.generation, generation)

        self.write("src/core.py", "def login():\n    return 4\n", root=worktree)
        changed = git_overlay.capture(OVERLAY, self.second)
        self.assertNotEqual(changed.digest, captured.digest)
        with self.assertRaises(StaleJobError) as stale:
            overlay_service.invalidate(self.project.id, InvalidateRequest(
                ref=OVERLAY, commit_sha=self.second, expected_head=self.second,
                overlay_hash=captured.digest, expected_generation=generation,
            ))
        self.assertEqual(stale.exception.status, 409)
        with self.database.transaction(self.project.id) as repos:
            advanced = FactsStore(repos.connection, self.project.id).watch(OVERLAY, self.second, changed.digest)
        self.assertEqual(advanced, generation + 1)
        with self.assertRaises(StaleJobError):
            overlay_service.invalidate(self.project.id, InvalidateRequest(
                ref=OVERLAY, commit_sha=self.second, expected_head=self.second,
                overlay_hash=changed.digest, expected_generation=generation,
            ))

    def test_stale_head_job_is_rejected_without_writing_tombstones(self):
        scope = self.scope(MAIN, self.second)
        fact = self.publish_code(scope)
        with self.assertRaises(StaleJobError) as stale:
            self.service.invalidate(self.project.id, InvalidateRequest(
                ref=MAIN, commit_sha=self.first, expected_head=self.first, previous_commit=self.first,
            ))
        self.assertEqual(stale.exception.status, 409)
        self.assertEqual(len(self.service.view(self.project.id, scope).facts), 1)
        with self.database.read(self.project.id) as repos:
            jobs = repos.connection.execute(
                "SELECT state,detail FROM fact_jobs WHERE project_id=?", (str(self.project.id),),
            ).fetchall()
        self.assertEqual(jobs[0]["state"], "rejected")
        self.assertIn("branch moved", jobs[0]["detail"])

    def test_model_attribution_requires_a_recorded_extraction_call(self):
        scope = self.scope(MAIN, self.second)
        self.publish_code(scope)
        view = self.service.project(self.project.id, scope)
        kinds = {unit.kind for unit in view.units}
        self.assertEqual(kinds, {"system", "feature", "code"})
        feature = next(unit for unit in view.units if unit.kind == "feature")
        self.assertEqual((feature.model_tag, feature.model_digest),
                         (self.provider.model_tag, self.provider.model_digest))
        self.assertEqual(self.provider.calls, 1)
        with self.database.read(self.project.id) as repos:
            store = FactsStore(repos.connection, self.project.id)
            self.assertEqual(len(store.calls(feature.id)), 1)
            self.assertEqual(store.calls(next(unit.id for unit in view.units if unit.kind == "code")), ())

        offline = FactsService(self.database, self.projects, provider_factory=lambda: None)
        feature_scope = self.scope(FEATURE, self.feature_commit)
        self.publish_code(feature_scope, "branch_only", "src/feature.py")
        offline_view = offline.project(self.project.id, feature_scope)
        self.assertTrue(all(unit.model_tag is None for unit in offline_view.units))
        with self.database.read(self.project.id) as repos:
            self.assertEqual(FactsStore(repos.connection, self.project.id).calls(feature_scope.identity(self.project.id)), ())

    def test_semantic_units_cite_code_evidence_from_maps(self):
        scope = self.scope(MAIN, self.second)
        fact = self.publish_code(scope)
        item = MapItem(
            id=str(fact.id), kind="feature", name="Login", description="Sign in through login().",
            path="src/core.py", start_line=1, end_line=2, excerpt="def login():",
            content_hash="c" * 64, source=str(fact.id),
        )
        with self.database.transaction(self.project.id) as repos:
            SemanticStore(repos.connection, self.project.id).save(MapView(
                ref=scope.ref, commit=scope.commit_sha, state="ready", items=(item,),
            ))
        view = FactsService(self.database, self.projects, provider_factory=lambda: None).project(
            self.project.id, scope,
        )
        feature = next(unit for unit in view.units if unit.kind == "feature" and unit.title == "Login")
        system = next(unit for unit in view.units if unit.kind == "system")
        self.assertEqual(feature.evidence_ids, (fact.id,))
        self.assertIn(fact.id, system.evidence_ids)
        self.assertTrue(all(str(evidence) in {str(fact.id)} for evidence in system.evidence_ids))

    def test_api_handlers_authenticate_and_return_409_on_snapshot_mismatch(self):
        scope = self.scope(MAIN, self.second)
        self.publish_code(scope)
        good = HTTPAuthorizationCredentials(scheme="Bearer", credentials=TOKEN)
        bad = HTTPAuthorizationCredentials(scheme="Bearer", credentials="wrong")
        with patch.dict("os.environ", {"GRAPHSYNC_API_TOKEN": TOKEN}):
            with self.assertRaises(ProjectError) as denied:
                authenticate(bad)
            self.assertEqual(denied.exception.status, 403)
            authenticate(good)
            view = get_facts(self.project.id, self.service, MAIN, self.second)
            self.assertEqual(len(view.facts), 1)
            with self.assertRaises(ProjectError) as mismatch:
                get_facts(self.project.id, self.service, MAIN, self.second, snapshot=uuid4())
            self.assertEqual(mismatch.exception.status, 409)
            history = get_fact_history(self.project.id, self.service, MAIN, "login")
            self.assertEqual(len(history.entries), 1)
            reviewed = review_fact(self.project.id, ReviewFact(
                ref=MAIN, commit_sha=self.second, fact_id=view.facts[0].id,
                expected_version=1, status="reviewed",
            ), self.service)
            self.assertEqual(reviewed.version, 2)
            with self.assertRaises(StaleJobError) as stale:
                invalidate_facts(self.project.id, InvalidateRequest(
                    ref=MAIN, commit_sha=self.first, expected_head=self.first, previous_commit=self.first,
                ), self.service)
            self.assertEqual(stale.exception.status, 409)


if __name__ == "__main__":
    from unittest import main
    main()
