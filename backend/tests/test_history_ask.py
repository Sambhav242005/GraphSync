"""Offline tests for branch history, semantic maps and revision-bound answers."""

from datetime import datetime, timezone
import os
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

from app.capabilities.skills import SkillService
from app.db import Database
from app.integrations.ollama import LocalModel, LocalModels, ModelReply
from app.knowledge.ask_service import KnowledgeService
from app.knowledge.ask_types import AskRequest
from app.knowledge.graph import GraphService
from app.knowledge.history import HistoryService
from app.knowledge.history_types import ReviewMapItem
from app.projects.models import ProjectRegistration
from app.projects.service import ProjectError, ProjectService

MAIN = "refs/heads/main"
FEATURE = "refs/heads/feature"
SOURCE = (
    "def helper():\n"
    "    return 42\n\n"
    "def login():\n"
    "    return helper()\n"
)


class FakeProvider:
    """Deterministic, fully offline stand-in for the two local Ollama tags."""

    decision_tag = "fake-decider:latest"
    chat_tag = "fake-extractor:latest"

    def __init__(self) -> None:
        self.health_calls = 0
        self.choice_calls = 0
        self.structured_calls = 0

    def health(self) -> LocalModels:
        self.health_calls += 1
        probe = datetime.now(timezone.utc)
        common = {"size": "1B", "health": "ready", "last_probe": probe}
        return LocalModels(models=(
            LocalModel(role="decision", tag=self.decision_tag, digest="d" * 64, **common),
            LocalModel(role="extraction", tag=self.chat_tag, digest="e" * 64, **common),
            LocalModel(role="synthesis", tag=self.chat_tag, digest="e" * 64, **common),
        ))

    def choice(self, question: str, criteria: dict[str, str]) -> ModelReply:
        self.choice_calls += 1
        choice = next(key for key in criteria if key != "abstain")
        return ModelReply({"choice": choice}, self.decision_tag, 2, 3, 1)

    def structured(self, instructions: str, data: dict, schema: dict, *, max_tokens: int = 384) -> ModelReply:
        self.structured_calls += 1
        properties = schema.get("properties", {})
        if "features" in properties:
            symbols = data.get("symbols") or [{"id": ""}]
            return ModelReply({
                "features": [{
                    "symbol": symbols[0]["id"], "title": symbols[0]["name"],
                    "summary": "Route authentication through helper.",
                }, {
                    "symbol": symbols[0]["id"], "title": "loads -> loads -> loads",
                    "summary": "Repeated tokens.",
                }, {
                    "symbol": symbols[0]["id"], "title": "observed_relationship_candidates: []",
                    "summary": "Echoes packet metadata.",
                }],
                "relationships": [],
            }, self.chat_tag, 3, 6, 2)
        if "sources" in properties:
            tools = data.get("tools") or {"semantic": ""}
            return ModelReply({"sources": [next(iter(tools))]}, self.chat_tag, 2, 4, 1)
        if "passages" in properties:
            evidence = data.get("evidence") or {}
            key = next(iter(evidence), None)
            passages = [] if key is None else [{"id": key, "quote": evidence[key][:24]}]
            return ModelReply({"passages": passages}, self.chat_tag, 3, 5, 2)
        if "statements" in properties:
            evidence = data.get("evidence") or {}
            key = next(iter(evidence), None)
            statements = [] if key is None else [{"text": "Grounded answer.", "evidence": key}]
            return ModelReply({"statements": statements}, self.chat_tag, 4, 8, 3)
        raise AssertionError(f"Unexpected schema: {sorted(properties)}")


class HistoryAskTest(TestCase):
    def setUp(self) -> None:
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.repo = folder / "repo"
        self.repo.mkdir()
        (self.repo / "app.py").write_text(SOURCE, encoding="utf-8")
        self.git("init", "-b", "main")
        self.git("add", "--all")
        self.git("commit", "-m", "Add authentication")
        (self.repo / "app.py").write_text(SOURCE + "\ndef extra():\n    return 7\n", encoding="utf-8")
        self.git("add", "--all")
        self.git("commit", "-m", "Add extra helper")
        self.commit = self.git("rev-parse", "HEAD")
        self.git("branch", "feature")
        self.git("checkout", "feature")
        (self.repo / "feature.py").write_text("def branch_only():\n    return True\n", encoding="utf-8")
        self.git("add", "--all")
        self.git("commit", "-m", "Add branch-only symbol")
        self.feature_commit = self.git("rev-parse", "HEAD")
        self.git("checkout", "main")

        database = Database(folder / "factory.sqlite3")
        database.migrate()
        self.database = database
        self.projects = ProjectService(database)
        self.project = self.projects.register(ProjectRegistration(
            repo_root=str(self.repo), integration_ref=MAIN, goal="Verify revision-bound knowledge.",
        )).project
        self.snapshot = next(item for item in self.projects.branches(self.project.id).snapshots
                             if item.ref == MAIN)
        self.provider = FakeProvider()
        self.history = HistoryService(database, self.projects, provider_factory=lambda: self.provider)
        self.knowledge = KnowledgeService(
            database, GraphService(database, self.projects), SkillService(database, self.projects),
            self.history, provider_factory=lambda: self.provider,
        )

    def git(self, *args: str) -> str:
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        result = run(
            ["git", "-c", "user.name=GraphSync Test", "-c", "user.email=test@example.invalid",
             "-c", "core.autocrlf=false", "-C", str(self.repo), *args],
            env=env, capture_output=True, text=True, timeout=15, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def scope(self) -> AskRequest:
        return AskRequest(
            snapshot_id=self.snapshot.id, ref=MAIN, commit_sha=self.commit,
            question="Which feature implements login?",
        )

    def build_map(self):
        return self.history.map(self.project.id, MAIN, self.commit, refresh=True)

    def test_timeline_and_detail_are_branch_scoped(self):
        timeline = self.history.timeline(self.project.id, MAIN)
        self.assertEqual((timeline.ref, timeline.head), (MAIN, self.commit))
        self.assertEqual(len(timeline.commits), 2)
        self.assertIsNone(timeline.overlay)
        self.assertIn(FEATURE, {branch.ref for branch in timeline.branches})

        feature = self.history.timeline(self.project.id, FEATURE)
        self.assertEqual(feature.head, self.feature_commit)
        self.assertEqual(len(feature.commits), 3)

        detail = self.history.detail(self.project.id, MAIN, self.commit)
        self.assertIn("app.py", detail.paths)
        self.assertIn("+def extra():", detail.patch)
        self.assertFalse(detail.compared)
        self.assertIsNone(detail.model)

        with self.assertRaises(ProjectError) as raised:
            self.history.detail(self.project.id, MAIN, self.feature_commit)
        self.assertEqual(raised.exception.code, "revision_outside_branch")

    def test_semantic_map_review_and_history(self):
        view = self.build_map()
        self.assertEqual((view.ref, view.commit, view.generation), (MAIN, self.commit, 0))
        self.assertEqual(view.state, "ready")
        features = [item for item in view.items if item.kind == "feature"]
        self.assertEqual([item.name for item in features], ["Route authentication through helper"])
        feature = features[0]
        self.assertEqual(feature.model, "fake-extractor:latest@" + "e" * 64)
        self.assertTrue(any(item.kind == "edge" and item.relation == "implemented_by"
                            and item.target == self._source_id(view, feature) for item in view.items))

        stored = self.history.get_map(self.project.id, MAIN, self.commit)
        self.assertEqual({item.id for item in stored.items}, {item.id for item in view.items})

        reviewed = self.history.review(self.project.id, ReviewMapItem(
            ref=MAIN, commit=self.commit, id=feature.id, expected_version=feature.version,
            status="reviewed", description="Reviewed against local evidence.",
        ))
        self.assertEqual((reviewed.status, reviewed.version), ("reviewed", feature.version + 1))
        updated = self.history.get_map(self.project.id, MAIN, self.commit)
        self.assertEqual(next(item for item in updated.items if item.id == feature.id).status, "reviewed")

        entries = self.history.map_history(self.project.id, MAIN, feature.id).entries
        self.assertGreaterEqual(len(entries), 2)
        self.assertEqual(entries[0].item.status, "reviewed")

        with self.assertRaises(ProjectError) as raised:
            self.history.review(self.project.id, ReviewMapItem(
                ref=MAIN, commit=self.commit, id=feature.id, expected_version=feature.version,
                status="disputed",
            ))
        self.assertEqual(raised.exception.code, "review_stale")

    @staticmethod
    def _source_id(view, feature) -> str:
        link = next(item for item in view.items if item.kind == "edge"
                    and item.relation == "implemented_by" and item.source == feature.id)
        return link.target

    def test_overlay_capture_diff_and_revision_guard(self):
        (self.repo / "app.py").write_text(SOURCE + "\ndef draft():\n    return 1\n", encoding="utf-8")
        timeline = self.history.timeline(self.project.id, MAIN)
        overlay = timeline.overlay
        self.assertIsNotNone(overlay)
        self.assertIn("app.py", overlay.paths)
        self.assertGreaterEqual(overlay.generation, 1)

        detail = self.history.detail(
            self.project.id, MAIN, self.commit, overlay=overlay.content_hash,
            generation=overlay.generation,
        )
        self.assertIn("+def draft():", detail.patch)
        self.assertIsNone(detail.task_id)
        self.assertIsNone(detail.attempt_id)

        view = self.history.map(
            self.project.id, MAIN, self.commit, overlay=overlay.content_hash,
            overlay_generation=overlay.generation, refresh=True,
        )
        self.assertEqual((view.overlay, view.generation), (overlay.content_hash, overlay.generation))
        self.assertTrue(view.items)

        with self.assertRaises(ProjectError) as raised:
            self.history.detail(self.project.id, MAIN, self.commit, overlay="0" * 64)
        self.assertEqual(raised.exception.code, "overlay_stale")

        reviewed = self.history.review(self.project.id, ReviewMapItem(
            ref=MAIN, commit=self.commit, overlay=overlay.content_hash,
            id=view.items[0].id, expected_version=view.items[0].version, status="reviewed",
        ))
        self.assertEqual(reviewed.status, "reviewed")

    def test_ask_compare_and_model_health(self):
        self.build_map()
        request = self.scope()

        answer = self.knowledge.ask(self.project.id, request)
        self.assertEqual(answer.scope.id, self.snapshot.id)
        self.assertEqual(answer.scope.commit_sha, self.commit)
        self.assertEqual(answer.mode, "routed")
        self.assertIn("Grounded answer.", answer.answer)
        self.assertTrue(answer.evidence)
        self.assertTrue(any(step.kind == "model" for step in answer.trace))
        self.assertTrue(any(step.kind == "tool" for step in answer.trace))
        self.assertEqual(answer.history_commit, None)

        pair = self.knowledge.compare(self.project.id, request)
        self.assertEqual(pair.scope.id, self.snapshot.id)
        self.assertEqual((pair.baseline.mode, pair.routed.mode), ("baseline", "routed"))
        self.assertIn("Grounded answer.", pair.routed.answer)

        models = self.knowledge.models().models
        self.assertEqual([model.role for model in models], ["decision", "extraction", "synthesis"])
        self.assertTrue(all(model.health == "ready" for model in models))

        foreign = request.model_copy(update={"snapshot_id": uuid4()})
        with self.assertRaises(ProjectError) as raised:
            self.knowledge.ask(self.project.id, foreign)
        self.assertEqual(raised.exception.code, "snapshot_changed")
