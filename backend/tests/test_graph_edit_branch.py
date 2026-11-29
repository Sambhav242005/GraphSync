"""Approved source-edit publication using real, isolated Git fixtures."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid5

from app.db import Database
from app.knowledge.edit_branch import GraphEditBranchService, GraphEditCommitRequest, _EditGit
from app.knowledge.graph import GraphService
from app.knowledge.graph_types import IndexGraphRequest
from app.knowledge.source_edit import GraphEditPreviewRequest, GraphSourceService
from app.main import app, contract_openapi
from app.projects.models import ProjectRegistration
from app.projects.service import ProjectError, ProjectService

BASE_REF = "refs/heads/main"
EDIT_PREFIX = "refs/heads/factory/edits/"
SOURCE = b"def calculate():\n    return 7\n"
PATCH = "def calculate():\n    return 8"
TOKEN = "approved-edit-test-token"


class GraphEditBranchTest(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.root = folder / "repo"
        self.root.mkdir()
        self.git("init", "--initial-branch=main")
        (self.root / "code.py").write_bytes(SOURCE)
        (self.root / "other.py").write_bytes(b"def untouched():\n    return 1\n")
        (self.root / ".gitattributes").write_text("code.py filter=fixture\n", encoding="utf-8")
        self.git("add", "--all")
        self.git("update-index", "--chmod=+x", "code.py")
        self.git("commit", "-m", "Temporary fixture")
        self.base = self.git("rev-parse", "HEAD").decode().strip()
        self.database = Database(folder / "graph.sqlite3")
        self.database.migrate()
        projects = ProjectService(self.database)
        self.project = projects.register(ProjectRegistration(
            repo_root=str(self.root), integration_ref=BASE_REF, goal="Verify approved edit",
        )).project
        self.graph = GraphService(self.database, projects)
        self.sources = GraphSourceService(self.database, self.graph)
        self.edits = GraphEditBranchService(self.database, self.graph)
        scope = projects.branches(self.project.id).snapshots[0]
        self.scope = IndexGraphRequest(snapshot_id=scope.id, ref=scope.ref, commit_sha=scope.commit_sha)
        graph = self.graph.index(self.project.id, self.scope)
        self.proof = next(node.evidence for node in graph.nodes if node.name == "calculate")

    def git(self, *arguments):
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS="0")
        result = run(
            ["git", "-c", "user.name=GraphSync Test", "-c", "user.email=tests@example.invalid",
             "-c", "core.autocrlf=false", "-C", str(self.root), *arguments],
            capture_output=True, env=env, timeout=15, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        return result.stdout

    def request(self, replacement=PATCH, *, approve=True):
        draft = GraphEditPreviewRequest(
            **self.scope.model_dump(), evidence_id=self.proof.id, expected_content_hash=self.proof.content_hash,
            replacement=replacement,
        )
        preview = self.sources.preview(self.project.id, draft)
        return GraphEditCommitRequest(
            **draft.model_dump(), expected_preview_hash=preview.preview_hash, approve=approve,
        )

    def branch(self, request):
        return EDIT_PREFIX + str(uuid5(self.project.id, f"approved-edit:{request.expected_preview_hash}"))

    def edit_refs(self):
        return self.git("for-each-ref", "--format=%(refname)", EDIT_PREFIX).decode().splitlines()

    def test_preserves_dirty_checkout_user_index_file_mode_and_other_source(self):
        request = self.request()
        (self.root / "code.py").write_bytes(b"staged human edit")
        self.git("add", "code.py")
        (self.root / "code.py").write_bytes(b"unstaged human edit")
        (self.root / "untracked.txt").write_bytes(b"preserve")
        index = (self.root / ".git" / "index").read_bytes()
        sentinel = self.root.parent / "filter-ran"
        self.git("config", "filter.fixture.clean", f'sh -c "echo ran > \'{sentinel.as_posix()}\'"')
        self.git("config", "filter.fixture.required", "true")
        hooks = self.root / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        hook = hooks / "reference-transaction"
        hook.write_text("#!/bin/sh\necho ran > '" + sentinel.as_posix() + "'\n", encoding="utf-8")
        hook.chmod(0o755)
        committed = self.edits.commit(self.project.id, request)
        self.assertTrue(committed.created)
        self.assertEqual(committed.branch_ref, self.branch(request))
        self.assertEqual(self.edit_refs(), [committed.branch_ref])
        self.assertEqual(self.git("rev-parse", "HEAD").decode().strip(), self.base)
        self.assertEqual(self.git("symbolic-ref", "HEAD").decode().strip(), BASE_REF)
        self.assertEqual(self.git("rev-parse", f"{committed.commit_sha}^").decode().strip(), self.base)
        self.assertEqual(self.git("show", f"{committed.commit_sha}:code.py"), PATCH.encode() + b"\n")
        self.assertTrue(self.git("ls-tree", committed.commit_sha, "--", "code.py").startswith(b"100755 blob "))
        self.assertEqual(self.git("diff", "--name-only", self.base, committed.commit_sha), b"code.py\n")
        self.assertEqual((self.root / ".git" / "index").read_bytes(), index)
        self.assertEqual((self.root / "code.py").read_bytes(), b"unstaged human edit")
        self.assertEqual((self.root / "untracked.txt").read_bytes(), b"preserve")
        self.assertFalse(sentinel.exists())

    def test_approval_review_hash_and_syntax_are_each_required(self):
        stable = self.request()
        missing = stable.model_copy(update={"approve": False})
        tampered = stable.model_copy(update={"replacement": "def calculate():\n    return 999"})
        invalid = self.request("def calculate(:")
        unchanged = self.request(SOURCE.decode().rstrip("\n"))
        for request, code, status in [
            (missing, "edit_approval_required", 403), (tampered, "edit_preview_changed", 409),
            (invalid, "edit_syntax_invalid", 422), (unchanged, "edit_no_changes", 422),
        ]:
            with self.subTest(code=code), self.assertRaises(ProjectError) as rejected:
                self.edits.commit(self.project.id, request)
            self.assertEqual((rejected.exception.code, rejected.exception.status), (code, status))
        self.assertEqual(self.edit_refs(), [])
        self.assertEqual(self.git("rev-parse", "HEAD").decode().strip(), self.base)

    def test_ref_move_during_publish_is_rejected_atomically(self):
        request = self.request()
        original = _EditGit._git

        def move_source(git, *arguments, **options):
            if arguments[0] == "update-ref":
                self.git("commit", "--allow-empty", "-m", "Advance input branch")
            return original(git, *arguments, **options)

        with patch.object(_EditGit, "_git", move_source):
            with self.assertRaisesRegex(ProjectError, "snapshot changed"):
                self.edits.commit(self.project.id, request)
        self.assertEqual(self.edit_refs(), [])
        self.assertNotEqual(self.git("rev-parse", "HEAD").decode().strip(), self.base)

    def test_concurrent_identical_retries_preserve_one_create_and_one_commit(self):
        request = self.request()
        with ThreadPoolExecutor(max_workers=2) as threads:
            results = tuple(threads.map(lambda _: self.edits.commit(self.project.id, request), range(2)))
        self.assertCountEqual([result.created for result in results], [True, False])
        self.assertEqual(len({result.commit_sha for result in results}), 1)
        self.assertEqual(self.edit_refs(), [self.branch(request)])
        self.assertFalse(self.edits.commit(self.project.id, request).created)

    def test_preexisting_reserved_branch_is_not_overwritten(self):
        request = self.request()
        ref = self.branch(request)
        self.git("update-ref", ref, self.base)
        with self.assertRaises(ProjectError) as rejected:
            self.edits.commit(self.project.id, request)
        self.assertEqual(rejected.exception.code, "edit_branch_conflict")
        self.assertEqual(self.git("rev-parse", ref).decode().strip(), self.base)

    def test_authenticated_commit_route_returns_201_and_200(self):
        path = "/api/v1/projects/{project_id}/knowledge/graph/edits/commit"
        if path not in contract_openapi()["paths"]:
            self.fail("Commit route must be mounted before handoff")
        request = self.request()
        with patch.dict(os.environ, {"GRAPHSYNC_API_TOKEN": TOKEN}), patch.object(
            app.state, "graph_service", self.graph, create=True,
        ), patch.object(app.state, "database", self.database, create=True):
            self.assertEqual(asyncio.run(self.fetch(request, None))[0], 401)
            status, fresh = asyncio.run(self.fetch(request, TOKEN))
            self.assertEqual(status, 201, fresh)
            status, reused = asyncio.run(self.fetch(request, TOKEN))
            self.assertEqual(status, 200, reused)
        self.assertEqual(reused["commit_sha"], fresh["commit_sha"])

    async def fetch(self, request, token):
        headers = [(b"content-type", b"application/json")]
        if token:
            headers.append((b"authorization", f"Bearer {token}".encode()))
        sent = []

        async def receive():
            return {"type": "http.request", "body": request.model_dump_json().encode()}

        async def send(message):
            sent.append(message)

        await app({
            "type": "http", "method": "POST", "path": f"/api/v1/projects/{self.project.id}/knowledge/graph/edits/commit",
            "headers": headers, "query_string": b"", "scheme": "http", "http_version": "1.1",
            "client": ("127.0.0.1", 4567), "server": ("127.0.0.1", 8000),
        }, receive, send)
        return sent[0]["status"], json.loads(sent[1]["body"])
