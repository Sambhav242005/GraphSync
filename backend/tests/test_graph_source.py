"""Exact source previews from committed graph evidence, using real Git objects."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from app.db import Database
from app.knowledge.graph import GraphService
from app.knowledge.graph_types import IndexGraphRequest
from app.knowledge.overlay import GraphOverlayService, GraphOverlayUpdate
from app.knowledge.source_edit import GraphEditPreviewRequest, GraphSourceService
from app.main import app, contract_openapi
from app.projects.models import ProjectRegistration
from app.projects.service import ProjectError, ProjectService

MAIN = "refs/heads/main"
PYTHON = "# café\r\n\r\ndef item():\r\n    return ('café', helper())\r\n\r\ndef helper():\r\n    return 7".encode()
TOKEN = "test-graph-source-token"


class GraphSourceTest(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.root = folder / "repo"
        self.root.mkdir()
        self.git("init", "--initial-branch=main")
        files = {
            "code.py": PYTHON,
            "sensitive.py": b'api_key = "test-credential-is-redacted"\ndef value():\n    return 1\n',
            ".aws/settings.py": b"def settings():\n    return 1\n",
            "view.tsx": b"export function view() { return <div>before</div>; }\n",
            "jsx.jsx": b"export function jsx() { return <p>before</p>; }\n",
            "typed.ts": b"export function typed(): number { return 1; }\n",
        }
        for relative, source in files.items():
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(source)
        self.git("add", "--all")
        self.git("commit", "-m", "Structured source fixtures")
        self.git("branch", "feature")
        self.database = Database(folder / "factory.sqlite3")
        self.database.migrate()
        self.projects = ProjectService(self.database)
        self.project_id = self.projects.register(ProjectRegistration(
            repo_root=str(self.root), integration_ref=MAIN, goal="Verify graph source previews",
        )).project.id
        self.graphs = GraphService(self.database, self.projects)
        self.sources = GraphSourceService(self.database, self.graphs)
        scope, feature = self.projects.branches(self.project_id).snapshots
        self.scope = IndexGraphRequest(snapshot_id=scope.id, ref=scope.ref, commit_sha=scope.commit_sha)
        self.feature = IndexGraphRequest(snapshot_id=feature.id, ref=feature.ref, commit_sha=feature.commit_sha)
        self.graph = self.graphs.index(self.project_id, self.scope)

    def git(self, *args, input=None):
        environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        command = run(
            ["git", "-c", "core.autocrlf=false", "-c", "user.name=GraphSync Test",
             "-c", "user.email=tests@example.invalid", "-C", str(self.root), *args],
            env=environment, input=input, capture_output=True, timeout=15, check=False,
        )
        self.assertEqual(command.returncode, 0, command.stderr.decode(errors="replace"))
        return command.stdout

    def evidence(self, path, name):
        return next(node.evidence for node in self.graph.nodes if node.path == path and node.name == name)

    def preview_request(self, evidence, replacement, **changes):
        return GraphEditPreviewRequest(
            **self.scope.model_dump(), evidence_id=evidence.id, replacement=replacement,
            expected_content_hash=changes.get("expected_content_hash", evidence.content_hash),
        )

    def test_utf8_offsets_crlf_preview_hash_and_no_writes(self):
        proof = next(edge.evidence for edge in self.graph.edges if edge.name == "helper" and edge.kind == "call")
        selected = self.sources.get(self.project_id, self.scope, proof.id)
        start = PYTHON.index(b"helper()")
        self.assertEqual((selected.range.start_byte, selected.range.end_byte), (start, start + len(b"helper()")))
        self.assertEqual((selected.range.start_line, selected.range.end_line, selected.text), (4, 4, "helper()"))
        self.assertTrue(selected.editable)
        with self.assertRaisesRegex(ProjectError, "source evidence changed"):
            self.sources.preview(self.project_id, self.preview_request(proof, "9", expected_content_hash="0" * 64))
        preview = self.sources.preview(self.project_id, self.preview_request(proof, "9"))
        self.assertTrue(preview.syntax.valid)
        self.assertIn("return ('café', 9)", preview.patch)
        same = self.sources.prepare_edit(self.project_id, self.preview_request(proof, "9"))
        self.assertEqual(same.preview.preview_hash, preview.preview_hash)
        self.assertEqual(same.original, PYTHON)
        self.assertEqual(same.updated, PYTHON[:start] + b"9" + PYTHON[start + len(b"helper()"):])
        other = self.sources.preview(self.project_id, self.preview_request(proof, "10"))
        self.assertNotEqual(other.preview_hash, preview.preview_hash)
        self.git("apply", "--check", "-", input=preview.patch.encode())
        self.assertEqual((self.root / "code.py").read_bytes(), PYTHON)
        self.assertEqual(self.git("status", "--porcelain"), b"")
        self.assertEqual(self.git("rev-parse", "HEAD").decode().strip(), self.scope.commit_sha)
        (self.root / "code.py").write_bytes(b"dirty checkout content")
        self.assertEqual(self.sources.get(self.project_id, self.scope, proof.id), selected)
        self.assertEqual((self.root / "code.py").read_bytes(), b"dirty checkout content")

    def test_redacted_protected_and_inexact_evidence_fails_closed(self):
        line = self.evidence("sensitive.py", "sensitive.py")
        selected = self.sources.get(self.project_id, self.scope, line.id)
        self.assertFalse(selected.editable)
        self.assertNotIn("test-credential-is-redacted", selected.text)
        self.assertIn("***", selected.text)
        other_line = self.evidence("sensitive.py", "value")
        self.assertFalse(self.sources.get(self.project_id, self.scope, other_line.id).editable)
        with self.assertRaises(ProjectError) as denied:
            self.sources.preview(self.project_id, self.preview_request(other_line, "def value():\n    return 3"))
        self.assertEqual((denied.exception.status, denied.exception.code), (403, "source_edit_denied"))
        protected = self.evidence(".aws/settings.py", "settings")
        with self.assertRaises(ProjectError) as denied:
            self.sources.get(self.project_id, self.scope, protected.id)
        self.assertEqual((denied.exception.status, denied.exception.code), (403, "source_access_denied"))
        file_node = self.evidence("code.py", "code.py")
        self.assertFalse(self.sources.get(self.project_id, self.scope, file_node.id).editable)
        helper = self.evidence("code.py", "helper")
        with self.assertRaises(ProjectError) as introduced:
            self.sources.preview(self.project_id, self.preview_request(helper, 'api_key = "new-test-value"'))
        self.assertEqual(introduced.exception.code, "source_edit_denied")

    def test_whole_file_grammar_checks_python_typescript_and_jsx(self):
        samples = [
            ("code.py", "helper", "python", "def helper():\n    return 8", "def helper(:"),
            ("typed.ts", "typed", "typescript", "function typed(): number { return 2; }", "function typed( {"),
            ("view.tsx", "view", "tsx", "function view() { return <span>after</span>; }", "function view() { return <span>; }"),
            ("jsx.jsx", "jsx", "javascript", "function jsx() { return <b>after</b>; }", "function jsx() { return <b>; }"),
        ]
        for path, symbol, language, okay, broken in samples:
            with self.subTest(path=path):
                proof = self.evidence(path, symbol)
                valid = self.sources.preview(self.project_id, self.preview_request(proof, okay))
                self.assertEqual((valid.syntax.language, valid.syntax.valid, valid.syntax.message), (language, True, None))
                invalid = self.sources.preview(self.project_id, self.preview_request(proof, broken))
                self.assertEqual((invalid.syntax.language, invalid.syntax.valid), (language, False))
                self.assertTrue(invalid.syntax.message)
                self.git("apply", "--check", "-", input=valid.patch.encode())
        self.assertEqual(self.git("status", "--porcelain"), b"")

    def test_ref_and_evidence_isolation_and_oversized_replacements(self):
        proof = self.evidence("code.py", "helper")
        self.graphs.index(self.project_id, self.feature)
        with self.assertRaises(ProjectError) as mismatch:
            self.sources.get(self.project_id, self.feature, proof.id)
        self.assertEqual((mismatch.exception.status, mismatch.exception.code), (404, "source_evidence_not_found"))
        with self.assertRaises(ProjectError) as oversized:
            self.sources.preview(self.project_id, self.preview_request(proof, "é" * 5_000))
        self.assertEqual((oversized.exception.status, oversized.exception.code), (413, "source_replacement_too_large"))
        self.git("commit", "--allow-empty", "-m", "Advance main")
        with self.assertRaises(ProjectError) as stale:
            self.sources.preview(self.project_id, self.preview_request(proof, "def helper():\n    return 9"))
        self.assertEqual((stale.exception.status, stale.exception.code), (409, "snapshot_changed"))

    def test_authenticated_wire_and_schema(self):
        proof = self.evidence("code.py", "helper")
        prefix = f"/api/v1/projects/{self.project_id}/knowledge/graph"
        schema = contract_openapi()
        components = schema["components"]["schemas"]
        self.assertTrue({"GraphSourceView", "GraphEditPreviewRequest", "GraphEditPreview"} <= set(components))
        query = {"snapshot": self.scope.snapshot_id, "ref": MAIN, "commit": self.scope.commit_sha, "evidence": proof.id}
        request = self.preview_request(proof, "def helper():\n    return 11")
        with patch.dict(os.environ, {"GRAPHSYNC_API_TOKEN": TOKEN}), patch.object(
            app.state, "graph_service", self.graphs, create=True,
        ), patch.object(app.state, "database", self.database, create=True):
            denied, _ = asyncio.run(self.fetch("GET", prefix + "/source", query=query))
            self.assertEqual(denied, 401)
            status, result = asyncio.run(self.fetch("GET", prefix + "/source", query=query, token=TOKEN))
            self.assertEqual((status, result["text"]), (200, "def helper():\r\n    return 7"))
            denied, _ = asyncio.run(self.fetch("POST", prefix + "/edits/preview", body=request.model_dump_json()))
            self.assertEqual(denied, 401)
            status, result = asyncio.run(self.fetch("POST", prefix + "/edits/preview", body=request.model_dump_json(), token=TOKEN))
        self.assertEqual((status, result["syntax"]["valid"], result["evidence_id"]), (200, True, str(proof.id)))

    def test_unsaved_sessions_keep_separate_structural_records_and_generations(self):
        proof = self.evidence("code.py", "helper")
        overlays = GraphOverlayService(self.sources)
        first = overlays.create(self.project_id, self.preview_request(proof, "def trial_a():\n    return 8"))
        second = overlays.create(self.project_id, self.preview_request(proof, "def trial_b():\n    return 9"))
        self.assertNotEqual(first.session_id, second.session_id)
        self.assertNotEqual(first.buffer_hash, second.buffer_hash)
        self.assertEqual(first.scope, self.graph.scope)
        self.assertEqual({item.name for item in first.records if item.kind == "definition"}, {"item", "trial_a"})
        self.assertEqual({item.name for item in second.records if item.kind == "definition"}, {"item", "trial_b"})
        self.assertEqual(overlays.get(self.project_id, self.scope, first.session_id), first)
        invalid = GraphOverlayUpdate(
            **self.preview_request(proof, "def trial_a(:").model_dump(), expected_generation=first.generation,
        )
        updated = overlays.update(self.project_id, invalid, first.session_id)
        self.assertEqual((updated.generation, updated.syntax.valid, updated.records), (2, False, ()))
        self.assertEqual(overlays.get(self.project_id, self.scope, second.session_id), second)
        self.assertEqual(self.graphs.get(self.project_id, self.scope), self.graph)
        self.assertEqual((self.root / "code.py").read_bytes(), PYTHON)
        with self.assertRaises(ProjectError) as stale_generation:
            overlays.update(self.project_id, invalid, first.session_id)
        self.assertEqual(stale_generation.exception.code, "overlay_version_conflict")
        with self.assertRaises(ProjectError) as wrong_scope:
            overlays.get(self.project_id, self.feature, first.session_id)
        self.assertEqual((wrong_scope.exception.status, wrong_scope.exception.code), (404, "overlay_not_found"))
        self.git("commit", "--allow-empty", "-m", "Move the base branch")
        with self.assertRaises(ProjectError) as stale_scope:
            overlays.get(self.project_id, self.scope, first.session_id)
        self.assertEqual(stale_scope.exception.code, "snapshot_changed")

    def test_concurrent_overlay_updates_allow_one_generation(self):
        proof = self.evidence("code.py", "helper")
        overlays = GraphOverlayService(self.sources)
        initial = overlays.create(self.project_id, self.preview_request(proof, "def initial():\n    return 8"))
        ready = Barrier(2)
        prepare_edit = self.sources.prepare_edit

        def prepare(*args):
            ready.wait(timeout=10)
            return prepare_edit(*args)

        def contender(value):
            edit = self.preview_request(proof, f"def trial_{value}():\n    return 9")
            update = GraphOverlayUpdate(**edit.model_dump(), expected_generation=initial.generation)
            try:
                return overlays.update(self.project_id, update, initial.session_id).generation
            except ProjectError as error:
                return error.code

        with patch.object(self.sources, "prepare_edit", side_effect=prepare), ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(contender, ("a", "b")))
        self.assertCountEqual(outcomes, [2, "overlay_version_conflict"])
        self.assertEqual(overlays.get(self.project_id, self.scope, initial.session_id).generation, 2)

    def test_overlay_capacity_and_expiry(self):
        proof = self.evidence("code.py", "helper")
        now = [1.0]
        overlays = GraphOverlayService(self.sources, max_sessions=1, lifetime=2, clock=lambda: now[0])
        draft = self.preview_request(proof, "def candidate():\n    return 8")
        first = overlays.create(self.project_id, draft)
        second = overlays.create(self.project_id, draft)
        with self.assertRaises(ProjectError) as evicted:
            overlays.get(self.project_id, self.scope, first.session_id)
        self.assertEqual(evicted.exception.code, "overlay_not_found")
        self.assertEqual(overlays.get(self.project_id, self.scope, second.session_id), second)
        now[0] = 3.0
        with self.assertRaises(ProjectError) as expired:
            overlays.get(self.project_id, self.scope, second.session_id)
        self.assertEqual(expired.exception.code, "overlay_not_found")

    def test_overlay_authentication_and_wire_shapes(self):
        proof = self.evidence("code.py", "helper")
        endpoint = f"/api/v1/projects/{self.project_id}/knowledge/graph/overlays"
        create = self.preview_request(proof, "def candidate():\n    return 8")
        schema = contract_openapi()
        self.assertTrue({"GraphOverlayView", "GraphOverlayUpdate"} <= set(schema["components"]["schemas"]))
        with patch.dict(os.environ, {"GRAPHSYNC_API_TOKEN": TOKEN}), patch.object(
            app.state, "graph_overlay_service", GraphOverlayService(self.sources), create=True,
        ):
            denied, _ = asyncio.run(self.fetch("POST", endpoint, body=create.model_dump_json()))
            self.assertEqual(denied, 401)
            status, body = asyncio.run(self.fetch("POST", endpoint, body=create.model_dump_json(), token=TOKEN))
            self.assertEqual((status, body["generation"], body["syntax"]["valid"]), (201, 1, True))
            path = f"{endpoint}/{body['session_id']}"
            query = {"snapshot": self.scope.snapshot_id, "ref": MAIN, "commit": self.scope.commit_sha}
            status, read = asyncio.run(self.fetch("GET", path, query=query, token=TOKEN))
            self.assertEqual((status, read), (200, body))
            updated = GraphOverlayUpdate(**create.model_dump(), expected_generation=1)
            status, changed = asyncio.run(self.fetch("POST", path, body=updated.model_dump_json(), token=TOKEN))
            self.assertEqual((status, changed["generation"]), (200, 2))

    async def fetch(self, method, path, *, query=None, body="", token=None):
        headers = [(b"content-type", b"application/json")] if body else []
        if token:
            headers.append((b"authorization", f"Bearer {token}".encode()))
        messages = []

        async def receive():
            return {"type": "http.request", "body": body.encode()}

        async def send(message):
            messages.append(message)

        await app({
            "type": "http", "method": method, "path": path, "headers": headers,
            "query_string": urlencode(query or {}).encode(), "scheme": "http", "http_version": "1.1",
            "client": ("127.0.0.1", 4567), "server": ("127.0.0.1", 8000),
        }, receive, send)
        return messages[0]["status"], json.loads(messages[1]["body"])
