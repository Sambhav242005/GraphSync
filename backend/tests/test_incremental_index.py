"""Incremental indexing over real local Git histories."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from app.contracts.domain import Project, Snapshot
from app.ingestion.incremental import IncrementalIndexer, StaleIndexError
from app.ingestion.models import IndexLimits
from test_indexer import git


class IncrementalIndexTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "repository"
        self.root.mkdir()
        git(self.root, "init", "-b", "main", "--object-format=sha1")
        self.project = Project(id=uuid4(), repo_root=str(self.root), integration_ref="refs/heads/main",
                               goal="Incremental index fixtures", policy_version=1)
        self.indexer = IncrementalIndexer(self.project)

    def write(self, path: str, content: str, root: Path | None = None) -> None:
        file = (root or self.root) / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content.encode("utf-8"))

    def snapshot(self, branch: str = "main", root: Path | None = None) -> Snapshot:
        return Snapshot(id=uuid4(), project_id=self.project.id, ref=f"refs/heads/{branch}",
                        commit_sha=git(root or self.root, "rev-parse", "HEAD"), state="ready")

    def commit(self, branch: str = "main", root: Path | None = None) -> Snapshot:
        checkout = root or self.root
        git(checkout, "add", "-A")
        git(checkout, "commit", "-m", "Fixture")
        return self.snapshot(branch, checkout)

    def test_reuses_unchanged_blobs_and_reports_transitive_importers(self):
        self.write("src/core.py", "def login(): return 1\n")
        self.write("src/service.py", "from .core import login\n")
        self.write("src/task.py", "from src.service import login\n")
        self.write("unrelated.ts", "const mode = 'test';\n")
        base = self.indexer.prepare(self.commit())
        self.write("src/core.py", "def login(): return 2\n")
        head = self.commit()
        with patch.object(self.indexer, "_parse", wraps=self.indexer._parse) as parse:
            updated = self.indexer.prepare(head, previous=base.index)
        self.assertEqual([call.args[0] for call in parse.call_args_list], ["src/core.py"])
        self.assertEqual(updated.previous_snapshot_id, base.index.snapshot_id)
        self.assertEqual(updated.changes.changed_paths, ("src/core.py",))
        self.assertEqual(updated.changes.affected_paths, ("src/service.py", "src/task.py"))
        self.assertEqual(updated.changes.reused_paths, ("src/service.py", "src/task.py", "unrelated.ts"))
        self.assertEqual(updated.changes.tombstones, ())
        self.assertFalse(updated.changes.dependency_scan_limited)
        self.assertEqual(updated.index.snapshot, head)

    def test_reports_renames_deletions_and_possible_js_importers(self):
        self.write("web/auth.ts", "export const tokenCheck = () => true;\n")
        self.write("web/consumer.ts", 'import { tokenCheck } from "./auth.js";\n')
        self.write("web/remove.py", "def legacy(): pass\n")
        self.write("web/style.css", "a {}")
        previous = self.indexer.prepare(self.commit()).index
        git(self.root, "mv", "web/auth.ts", "web/identity.ts")
        git(self.root, "rm", "web/remove.py")
        self.write("web/new.ts", "export const added = 1;\n")
        updated = self.indexer.prepare(self.commit(), previous=previous)
        self.assertEqual([(pair.former_path, pair.path) for pair in updated.changes.renamed_paths],
                         [("web/auth.ts", "web/identity.ts")])
        self.assertEqual(updated.changes.deleted_paths, ("web/remove.py",))
        self.assertEqual(updated.changes.added_paths, ("web/new.ts",))
        self.assertEqual(updated.changes.tombstones, ("web/auth.ts", "web/remove.py"))
        self.assertEqual(updated.changes.affected_paths, ("web/consumer.ts",))
        self.assertEqual(updated.changes.reused_paths, ("web/consumer.ts",))
        renamed = next(file for file in updated.index.files if file.path == "web/identity.ts")
        self.assertTrue(all(record.span.path == renamed.path for record in renamed.records))
        self.assertFalse(set(updated.changes.tombstones) & {file.path for file in updated.index.files})

    def test_branch_isolation_merge_and_revert(self):
        self.write("service.ts", "export const initial = 'main';\n")
        base_main = self.indexer.prepare(self.commit()).index
        feature_path = self.root.parent / "feature"
        git(self.root, "worktree", "add", "-b", "feature", str(feature_path), base_main.snapshot.commit_sha)
        base_feature = self.indexer.prepare(self.snapshot("feature", feature_path)).index
        self.write("service.ts", "export const featureOnly = 'feature';\n", feature_path)
        head_feature = self.commit("feature", feature_path)
        feature_update = self.indexer.prepare(head_feature, previous=base_feature)
        unchanged_main = self.indexer.prepare(base_main.snapshot, previous=base_main)
        self.assertEqual(feature_update.changes.modified_paths, ("service.ts",))
        self.assertEqual(unchanged_main.changes.changed_paths, ())
        self.assertEqual(unchanged_main.changes.reused_paths, ("service.ts",))
        self.assertIn("initial", {span.symbol for span in unchanged_main.index.spans})
        self.assertNotIn("featureOnly", {span.symbol for span in unchanged_main.index.spans})
        with self.assertRaisesRegex(ValueError, "same branch"):
            self.indexer.prepare(head_feature, previous=base_main)

        git(self.root, "merge", "--no-ff", "--no-edit", "feature")
        merge = self.snapshot()
        merged = self.indexer.prepare(merge, previous=base_main)
        self.assertEqual(merged.changes.modified_paths, ("service.ts",))
        self.assertIn("featureOnly", {span.symbol for span in merged.index.spans})
        git(self.root, "revert", "--no-edit", "-m", "1", merge.commit_sha)
        reverted = self.indexer.prepare(self.snapshot(), previous=merged.index)
        self.assertEqual(reverted.changes.modified_paths, ("service.ts",))
        self.assertIn("initial", {span.symbol for span in reverted.index.spans})
        self.assertEqual(self.indexer.prepare(head_feature, previous=feature_update.index).changes.changed_paths, ())

    def test_stale_job_is_discarded_and_publication_guard_rechecks(self):
        self.write("source.py", "def first(): pass\n")
        first = self.commit()
        ready_to_publish = self.indexer.prepare(first)
        real_index = self.indexer.index

        def move_ref_during_index(*args, **kwargs):
            result = real_index(*args, **kwargs)
            self.write("source.py", "def next_version(): pass\n")
            self.commit()
            return result

        with patch.object(self.indexer, "index", side_effect=move_ref_during_index):
            with self.assertRaisesRegex(StaleIndexError, "branch moved"):
                self.indexer.prepare(first)
        with self.assertRaisesRegex(StaleIndexError, "branch moved"):
            self.indexer.assert_current(ready_to_publish.index.snapshot)
        with patch.object(self.indexer, "index") as parser:
            with self.assertRaises(StaleIndexError):
                self.indexer.prepare(first)
            parser.assert_not_called()
        self.assertEqual(self.indexer.index(first).snapshot, first)

    def test_limited_inventory_is_never_mistaken_for_deletion_and_overlay_is_explicit(self):
        bounded = IncrementalIndexer(self.project, limits=IndexLimits(max_files=1))
        self.write("b.py", "b()\n")
        first = self.commit()
        previous = bounded.prepare(first).index
        self.write("a.py", "a()\n")
        next_snapshot = self.commit()
        result = bounded.prepare(next_snapshot, previous=previous)
        self.assertEqual([file.path for file in result.index.files], ["a.py"])
        self.assertEqual(result.changes.added_paths, ("a.py",))
        self.assertEqual(result.changes.tombstones, ())
        self.assertTrue(result.changes.dependency_scan_limited)
        overlay = next_snapshot.model_copy(update={
            "worktree_id": uuid4(), "overlay_hash": "a" * 64, "overlay_generation": 1,
        })
        with self.assertRaisesRegex(ValueError, "captured overlay"):
            bounded.prepare(overlay, previous=previous)
