"""Structural index acceptance against immutable local Git snapshots."""

from hashlib import sha256
import os
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

from app.contracts.domain import Project, Snapshot
from app.ingestion.git_source import GitSourceError
from app.ingestion.indexer import StructuralIndexer
from app.ingestion.models import IndexLimits


def git(root: Path, *args: str) -> str:
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    result = run(
        ["git", "-C", str(root), "-c", "user.name=GraphSync Test",
         "-c", "user.email=test@example.invalid", "-c", "core.autocrlf=false", *args],
        check=True, capture_output=True, encoding="utf-8", env=env, timeout=15,
    )
    return result.stdout.strip()


PYTHON_SOURCE = (
    "# coding: latin-1\n"
    "from .core import login as authenticate\n"
    "__all__ = ['entrée']\n"
    "@api.get('/entry')\n"
    "def entrée():\n"
    "    return authenticate()\n"
    "def test_access():\n"
    "    return choose()()\n"
).encode("latin-1")


class IndexerTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.root = Path(directory) / "repository"
        self.root.mkdir()
        git(self.root, "init", "--object-format=sha1", "-b", "main")
        self.project = Project(
            id=uuid4(), repo_root=str(self.root), integration_ref="refs/heads/main",
            goal="Index fixture source", policy_version=1,
        )

    def write(self, path: str, source: str | bytes, *, root: Path | None = None) -> None:
        file = (root or self.root) / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(source.encode("utf-8") if isinstance(source, str) else source)

    def commit(self, *, ref: str = "main", root: Path | None = None) -> Snapshot:
        root = root or self.root
        git(root, "add", "--all")
        git(root, "commit", "-m", f"Fixture {ref}")
        return Snapshot(
            id=uuid4(), project_id=self.project.id, ref=f"refs/heads/{ref}",
            commit_sha=git(root, "rev-parse", "HEAD"),
        )

    def test_python_index_has_exact_source_spans_and_resolution(self):
        self.write("app/access.py", PYTHON_SOURCE)
        self.write("README.md", "unsupported")
        snapshot = self.commit()
        indexed = StructuralIndexer(self.project).index(snapshot)
        self.assertEqual(indexed.snapshot, snapshot)
        self.assertEqual(indexed.snapshot_id, snapshot.id)
        self.assertEqual(indexed.unsupported_paths, ("README.md",))
        file = next(file for file in indexed.files if file.path == "app/access.py")
        self.assertEqual(file.content_hash, sha256(PYTHON_SOURCE).hexdigest())
        self.assertEqual(file.git_oid, git(self.root, "rev-parse", "HEAD:app/access.py"))
        self.assertEqual(file.state, "indexed")
        self.assertTrue(file.parser_version.startswith("python-ast "))
        by_kind_and_name = {(item.kind, item.name): item for item in file.records}
        symbol = by_kind_and_name["definition", "entrée"]
        self.assertEqual((symbol.span.start_line, symbol.span.end_line), (5, 6))
        self.assertEqual((symbol.start_column_utf8, symbol.end_column_utf8), (0, 25))
        node = by_kind_and_name["import", "authenticate"]
        self.assertEqual((node.span.start_line, node.start_column_utf8, node.end_column_utf8), (2, 18, 39))
        self.assertEqual(node.target, ".core.login")
        self.assertEqual(node.resolution, "unresolved")
        route = by_kind_and_name["route", "GET /entry"]
        self.assertEqual((route.span.start_line, route.start_column_utf8), (4, 1))
        self.assertEqual((route.target, route.resolution), ("entrée", "heuristic"))
        self.assertIn(("export", "entrée"), by_kind_and_name)
        self.assertIn(("test", "test_access"), by_kind_and_name)
        self.assertEqual(by_kind_and_name["call", "authenticate"].container, "entrée")
        self.assertIsNone(by_kind_and_name["call", "<dynamic>"].target)

    def test_javascript_typescript_and_tsx_have_structural_records(self):
        self.write("web/api.js", 'import { login } from "./auth";\napp.post("/login", login);\n')
        self.write("web/app/api/users/[name]/route.ts", 'export async function GET() { return list(); }\n')
        self.write("web/check.spec.tsx", 'export const Hello = () => <span>Hello</span>;\ntest("renders", () => Hello());\n')
        self.write("web/card.jsx", 'const Label = () => <b>Label</b>;\nexport const Card = () => <Label />;\n')
        self.write("web/typed.tsx", 'const Child = () => <i />;\nexport const Parent = (): JSX.Element => <Child />;\n')
        result = StructuralIndexer(self.project).index(self.commit())
        files = {file.path: file for file in result.files}
        for path, kind, name, line in (
            ("web/api.js", "import", "./auth", 1),
            ("web/api.js", "route", "POST /login", 2),
            ("web/app/api/users/[name]/route.ts", "definition", "GET", 1),
            ("web/app/api/users/[name]/route.ts", "export", "GET", 1),
            ("web/app/api/users/[name]/route.ts", "route", "GET /api/users/[name]", 1),
            ("web/check.spec.tsx", "definition", "Hello", 1),
            ("web/check.spec.tsx", "export", "Hello", 1),
            ("web/check.spec.tsx", "test", "renders", 2),
            ("web/card.jsx", "render", "Label", 2),
            ("web/typed.tsx", "render", "Child", 2),
        ):
            record = next(item for item in files[path].records if (item.kind, item.name) == (kind, name))
            self.assertEqual(record.span.start_line, line)
            self.assertTrue(files[path].parser_version.startswith("tree-sitter "))
        self.assertEqual(files["web/check.spec.tsx"].language, "tsx")
        self.assertEqual(files["web/card.jsx"].language, "javascript")
        calls = [item for item in files["web/api.js"].records if item.kind == "call"]
        self.assertEqual([(call.target, call.resolution) for call in calls], [("app.post", "unresolved")])

    def test_branch_worktrees_and_dirty_content_stay_distinct(self):
        self.write("source.py", "def original(): pass\n")
        main = self.commit()
        feature_root = self.root.parent / "feature"
        git(self.root, "worktree", "add", "-b", "feature", str(feature_root), main.commit_sha)
        self.write("source.py", "def feature_only(): pass\n", root=feature_root)
        feature = self.commit(ref="feature", root=feature_root)
        self.write("source.py", "def dirty_main(): pass\n")
        self.write("untracked.py", "def invisible(): pass\n")

        indexer = StructuralIndexer(self.project)
        for snapshot, symbol in ((main, "original"), (feature, "feature_only")):
            result = indexer.index(snapshot)
            self.assertEqual([file.path for file in result.files], ["source.py"])
            self.assertEqual([span.symbol for span in result.spans], [symbol])
            self.assertEqual(result.snapshot.ref, snapshot.ref)
        self.assertEqual(indexer.history(main, "source.py").commits, (main.commit_sha,))
        self.assertEqual(indexer.history(feature, "source.py").commits, (feature.commit_sha, main.commit_sha))
        head_only = indexer.history(feature, "source.py", limit=1)
        self.assertEqual(head_only.commits, (feature.commit_sha,))
        self.assertTrue(head_only.truncated)
        self.assertFalse(head_only.shallow)
        self.assertEqual(git(self.root, "branch", "--show-current"), "main")
        self.assertEqual((self.root / "source.py").read_bytes(), b"def dirty_main(): pass\n")
        overlay = main.model_copy(update={"worktree_id": uuid4(), "overlay_hash": "a" * 64, "overlay_generation": 1})
        with self.assertRaisesRegex(ValueError, "captured overlay"):
            indexer.index(overlay)
        with self.assertRaisesRegex(ValueError, "project scope"):
            indexer.index(main.model_copy(update={"project_id": uuid4()}))
        unavailable = main.model_copy(update={"state": "unavailable"})
        with self.assertRaisesRegex(ValueError, "unavailable"):
            indexer.index(unavailable)
        with self.assertRaisesRegex(ValueError, "unavailable"):
            indexer.history(unavailable, "source.py")

    def test_exclusions_literal_paths_and_partial_coverage(self):
        self.write(".env", "LOCAL_PASSWORD=fixture-only")
        self.write("node_modules/generated.js", "const hidden = true;")
        self.write("a[0].py", "def first(): return 1\ndef second(): return 2\n")
        self.write("a0.py", "def different(): pass\n")
        self.write("b.py", "x = " + repr("a" * 200))
        self.write("c.js", b"\xff")
        snapshot = self.commit()
        indexer = StructuralIndexer(self.project, limits=IndexLimits(max_file_bytes=80, max_records_per_file=1))
        result = indexer.index(snapshot)
        self.assertEqual(result.excluded_paths, 2)
        self.assertEqual([(file.path, file.state) for file in result.files], [
            ("a0.py", "indexed"), ("a[0].py", "record_limit"), ("b.py", "file_limit"), ("c.js", "parse_error"),
        ])
        self.assertNotIn("fixture-only", result.model_dump_json())
        self.assertEqual([file.path for file in indexer.index(snapshot, ("a[0].py",)).files], ["a[0].py"])
        with self.assertRaisesRegex(ValueError, "repository-relative"):
            indexer.index(snapshot, ("../outside.py",))
        with self.assertRaisesRegex(ValueError, "index scope"):
            indexer.history(snapshot, ".env")
        limited = StructuralIndexer(self.project, limits=IndexLimits(max_files=1)).index(snapshot)
        self.assertEqual((len(limited.files), limited.omitted_paths), (1, 3))
        with self.assertRaisesRegex(GitSourceError, "exceeded"):
            StructuralIndexer(self.project, limits=IndexLimits(max_tree_bytes=20)).index(snapshot)

    def test_sha256_objects_are_supported(self):
        root = self.root.parent / "sha256-repository"
        root.mkdir()
        git(root, "init", "--object-format=sha256", "-b", "main")
        self.write("source.py", "def sha256_fixture(): pass\n", root=root)
        project = self.project.model_copy(update={"repo_root": str(root)})
        snapshot = self.commit(root=root)
        result = StructuralIndexer(project).index(snapshot)
        self.assertEqual(len(snapshot.commit_sha), 64)
        self.assertEqual(len(result.files[0].git_oid), 64)
        self.assertEqual(result.spans[0].symbol, "sha256_fixture")
