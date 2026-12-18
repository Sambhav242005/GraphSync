"""Offline, pinned Git fixtures. No live provider is needed."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from app.agents import repository as worker
from app.agents import retrieval
from app.agents.routing import choose_symbol
from app.agents.session import CodexSession
from app.contracts.domain import Project, Snapshot
from app.contracts.ports import DecisionResult
from app.ingestion.indexer import StructuralIndexer
from test_indexer import git


class RetrievalTests(TestCase):
    def test_graph_selects_importing_test_and_helper_beyond_display_limit(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        git(root, "init", "-b", "main")
        project = Project(id=uuid4(), repo_root=str(root), integration_ref="refs/heads/main",
                          goal="Test scoped retrieval", policy_version=1)
        files = {f"noise{i}.py": "def distract(): pass\n" for i in range(260)}
        files.update({
            "z.py": "def untouched(): pass\ndef adjust(v): return v + 1\ndef calculate(v):\n    return adjust(v)\n",
            "other.py": "def calculate(v): return 0\n",
            "test_z.py": "from z import calculate\ndef test_invoice():\n    assert calculate(2) == 3\n"
                         "def test_unrelated(): pass\n",
            "test_wrong.py": "from other import calculate\ndef test_noise(): assert calculate(0) == 0\n",
        })
        for path, text in files.items():
            (root / path).write_bytes(text.encode())
        (root / "private.py").write_text("def calculate(): pass")
        git(root, "add", ".")
        git(root, "commit", "-m", "First")
        snap = Snapshot(id=uuid4(), project_id=project.id, ref=project.integration_ref,
                        commit_sha=git(root, "rev-parse", "HEAD"))
        indexer = StructuralIndexer(project, limits=retrieval.LIMITS)
        index = indexer.index(snap, eligible_paths=frozenset(files))
        self.assertEqual(len(index.files), len(files))
        with self.assertRaisesRegex(ValueError, "budget"):
            indexer.index(snap, previous=index, eligible_paths=frozenset(files), max_records=8)
        self.assertNotIn("private.py", [f.path for f in index.files])

        def pick(request):
            self.assertNotIn("return adjust", request.context)
            self.assertIn("calculate in z.py", request.context)
            return DecisionResult(selected_ids=("f1",), mode="model", reason_code="local_choice",
                                  model_version="fixture", duration_ms=1)

        with patch.dict(os.environ, GRAPHSYNC_SYSTEM1="ollama"), patch(
                "app.agents.routing.LocalDecision.select", side_effect=pick):
            spans, receipt = retrieval.select(index, files, "Fix calculate", [])
        self.assertEqual(receipt["selected"], "calculate in z.py")
        self.assertGreater(receipt["graph_edges"], 0)
        self.assertEqual(set(spans), {"z.py", "test_z.py"})
        shown, ranges = retrieval.excerpts(files, spans, {}, spans, "Fix calculate")
        self.assertEqual(ranges["z.py"], [[2, 4]])
        self.assertIn("test_invoice", shown["test_z.py"])
        self.assertNotIn("unrelated", shown["test_z.py"])
        self.assertNotIn("untouched", shown["z.py"])

        (root / "z.py").write_bytes(b"def renamed(): pass\n")
        git(root, "commit", "-am", "Second")
        new = snap.model_copy(update=dict(id=uuid4(), commit_sha=git(root, "rev-parse", "HEAD")))
        with patch.object(indexer, "_parse", wraps=indexer._parse) as parse:
            next_index = indexer.index(new, previous=index, eligible_paths=frozenset(files))
        self.assertEqual(parse.call_count, 1)
        self.assertEqual(parse.call_args.args[0], "z.py")
        self.assertEqual(retrieval.select(next_index, files, "Fix renamed", [])[0], {})
        with self.assertRaises(ValueError):
            indexer.index(new.model_copy(update={"ref": "refs/heads/other"}), previous=index)

    def test_local_abstention_or_foreign_id_keeps_deterministic_rank(self):
        for ids in [(), ("foreign",)]:
            result = DecisionResult(selected_ids=ids, mode="model" if ids else "abstained",
                                    model_version="fixture", duration_ms=1, reason_code="no_match")
            with patch.dict(os.environ, GRAPHSYNC_SYSTEM1="ollama"), patch(
                    "app.agents.routing.LocalDecision.select", return_value=result):
                picked, receipt = choose_symbol("Fix a", ["a", "b"])
            self.assertEqual(picked, 0)
            self.assertIsNone(receipt["choice"])

    def test_edits_are_confined_to_visible_lines_and_repairs_track_insertions(self):
        files = {"app.py": "hidden = True\nx = 1\nprivate = 2\ny = 4\n"}
        shown = {"app.py": [[2, 2], [4, 4]]}
        def apply(before, after, revised=None):
            return worker.apply_edits(files, set(files), set(files),
                                      [worker.Edit(path="app.py", before=before, after=after)],
                                      visible=shown, revised=revised)
        with self.assertRaisesRegex(worker.Blocked, "outside"):
            apply("hidden = True", "hidden = False")
        with self.assertRaises(worker.EditMismatch) as mismatch:
            apply("hidden = False", "hidden = 0")
        self.assertNotIn("hidden = True", mismatch.exception.feedback)
        revised = {}
        candidate = apply("x = 1", "x = 2\nz = 3", revised)
        self.assertEqual(revised["app.py"], [[2, 3], [5, 5]])
        repair, _ = retrieval.excerpts(candidate, list(files), files, revised, "")
        self.assertEqual(repair["app.py"], "x = 2\nz = 3\n\n… omitted …\ny = 4\n")

    def test_thread_retention_never_expands_a_reviewed_line(self):
        files = {"app.py": "shown = 1\nhidden = 2\n"}
        for after, expected in [("shown = 3\n", {"app.py": [[1, 1]]}), ("shown = 3; ", {})]:
            retained = {}
            worker.apply_edits(files, set(files), set(files),
                               [worker.Edit(path="app.py", before="shown = 1\n", after=after)],
                               visible={"app.py": [[1, 1]]}, revised={}, retained=retained)
            self.assertEqual(retained, expected)

    def test_source_and_worker_budgets_before_provider(self):
        files = {str(i): "é\n" * 9000 for i in range(10)}
        shown, _ = retrieval.excerpts(files, list(files), {}, {p: [[1, 9000]] for p in files}, "")
        self.assertLessEqual(sum(len(v.encode()) for v in shown.values()), retrieval.SOURCE_BYTES)
        with CodexSession() as session:
            session.persist = Mock()
            session.start = Mock()
            with self.assertRaisesRegex(worker.Blocked, "budget"):
                session.turn({}, "task", "é" * 18000, {})
            session.total_tokens = 64000
            with self.assertRaisesRegex(worker.Blocked, "budget"):
                session.turn({}, "task", "short", {})
            session.start.assert_not_called()
