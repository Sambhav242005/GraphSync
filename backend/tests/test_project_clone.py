"""Exercise GitHub import against a local Git transport fixture."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from app.db import Database
from app.main import app, contract_openapi
from app.projects.clone import CloneError, _clone, _command, _git_env, _github_identity
from app.projects.models import ProjectClone
from app.projects.service import ProjectError, ProjectService

URL = "https://github.com/Example/Project"
CANONICAL = "https://github.com/example/project.git"
TRUNK = "refs/heads/trunk"
FEATURE = "refs/heads/feature"
TOKEN = "github-import-test-token"


class ProjectCloneTest(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.source = folder / "fixture"
        self.source.mkdir()
        self.git(self.source, "init", "--initial-branch=trunk")
        (self.source / "README.md").write_text("fixture", encoding="utf-8")
        self.git(self.source, "add", "--all")
        self.git(self.source, "commit", "-m", "Create fixture")
        self.git(self.source, "branch", "feature")
        self.trunk_sha = self.git(self.source, "rev-parse", "HEAD")
        self.managed = folder / "data" / "clones"
        self.database = Database(self.managed.parent / "state.sqlite3")
        self.database.migrate()
        self.projects = ProjectService(self.database)

    def git(self, root: Path, *args: str) -> str:
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        result = subprocess.run(
            ["git", "-c", "user.name=GraphSync Test", "-c", "user.email=test@example.invalid",
             "-c", "core.autocrlf=false", "-C", str(root), *args],
            capture_output=True, env=env, timeout=15, check=False, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def fixture_clone(self, url: str, path: Path, ref: str | None, home: Path, timeout: float) -> None:
        self.assertEqual(url, CANONICAL)
        self.assertEqual(path.parent, home)
        self.assertTrue(home.is_relative_to(self.managed))
        self.assertGreater(timeout, 0)
        self.assertLessEqual(timeout, 90)
        branch = (f"--branch={ref.removeprefix('refs/heads/')}",) if ref else ()
        self.git(home, "clone", "--no-local", *branch, "--", str(self.source), str(path))
        self.git(path, "remote", "set-url", "origin", url)

    def request(self, **fields) -> ProjectClone:
        return ProjectClone(github_url=fields.pop("github_url", URL), goal="Import fixture", **fields)

    def test_canonicalizes_public_urls_and_rejects_redirectable_or_non_git_urls(self):
        for value in (URL, URL + "/", URL + ".git", URL + ".GIT/", "HTTPS://GITHUB.COM/example/project"):
            self.assertEqual(_github_identity(value), ("example", "project", CANONICAL))
        with patch("app.projects.clone._clone") as transport:
            for value in (
                "http://github.com/example/project", "https://github.com:443/example/project",
                "https://evil@github.com/example/project", "https://github.com.evil/example/project",
                "https://github.com/example/project/issues", URL + "?auth=x", URL + "#frag",
                "https://github.com/example/%2e%2e", "https://github.com/example/..",
                "https://github.com/example/.", "https://github.com/example/.git",
                "--upload-pack=x", "git@github.com:example/project.git", URL + "\\", URL + "\n",
            ):
                with self.subTest(value=value), self.assertRaisesRegex(ProjectError, "public HTTPS") as rejected:
                    self.projects.clone(self.request(github_url=value))
                self.assertEqual((rejected.exception.status, rejected.exception.code), (422, "invalid_github_url"))
            transport.assert_not_called()
        self.assertFalse(self.managed.exists())

    def test_default_branch_registration_and_concurrent_retry_share_one_checkout(self):
        aliases = (URL, "https://github.com/example/project.git/")
        with patch("app.projects.clone._clone", side_effect=self.fixture_clone) as transport:
            with ThreadPoolExecutor(max_workers=2) as workers:
                outcomes = list(workers.map(
                    lambda url: self.projects.clone(self.request(github_url=url)), aliases,
                ))
            transport.assert_called_once()
        self.assertCountEqual([result.created for result in outcomes], [True, False])
        first, second = (entry.project for entry in outcomes)
        self.assertEqual(first, second)
        self.assertEqual(first.integration_ref, TRUNK)
        self.assertEqual(Path(first.repo_root).parent, self.managed)
        self.assertEqual(self.projects.branches(first.id).snapshots[0].commit_sha, self.trunk_sha)
        self.assertEqual(self.git(self.source, "status", "--porcelain"), "")
        self.assertEqual(self.projects.projects(), (first,))
        self.assertEqual(list(self.managed.iterdir()), [Path(first.repo_root)])

    def test_explicit_branch_is_bound_and_existing_managed_checkout_is_untouched(self):
        with patch("app.projects.clone._clone", side_effect=self.fixture_clone) as transport:
            result = self.projects.clone(self.request(integration_ref=FEATURE))
            path = Path(result.project.repo_root)
            (path / "README.md").write_text("preserve dirty work", encoding="utf-8")
            before = (path / ".git" / "HEAD").read_bytes()
            repeated = self.projects.clone(self.request())
            self.assertFalse(repeated.created)
            self.assertEqual(repeated.project, result.project)
            self.assertEqual(repeated.project.integration_ref, FEATURE)
            self.assertEqual((path / ".git" / "HEAD").read_bytes(), before)
            self.assertEqual((path / "README.md").read_text(encoding="utf-8"), "preserve dirty work")
            transport.assert_called_once()

    def test_failed_checkout_leaves_no_partial_managed_path_and_can_retry(self):
        def fail(_url, path, _ref, _home, _timeout):
            path.mkdir()
            (path / "partial.txt").write_text("incomplete", encoding="utf-8")
            raise CloneError("github_clone_timeout", "The GitHub clone did not finish in time.", status=504)

        with patch("app.projects.clone._clone", side_effect=fail):
            with self.assertRaises(ProjectError) as rejected:
                self.projects.clone(self.request())
        self.assertEqual((rejected.exception.status, rejected.exception.code), (504, "github_clone_timeout"))
        self.assertEqual(self.projects.projects(), ())
        self.assertEqual(list(self.managed.iterdir()), [])
        with patch("app.projects.clone._clone", side_effect=self.fixture_clone):
            self.assertTrue(self.projects.clone(self.request()).created)

    def test_preexisting_unowned_destination_is_preserved(self):
        digest = sha256(CANONICAL.encode()).hexdigest()
        destination = self.managed / f"example--project--{digest[:20]}"
        destination.mkdir(parents=True)
        protected = destination / "keep.txt"
        protected.write_text("owned elsewhere", encoding="utf-8")
        with patch("app.projects.clone._clone") as transport:
            with self.assertRaisesRegex(ProjectError, "existing clone path"):
                self.projects.clone(self.request())
            transport.assert_not_called()
        self.assertEqual(protected.read_text(encoding="utf-8"), "owned elsewhere")

    def test_clone_command_and_child_environment_are_restricted(self):
        home = self.source
        destination = home / "checkout"
        command = _command(CANONICAL, destination, "refs/heads/-looks-like-option", home)
        self.assertIn("--branch=-looks-like-option", command)
        self.assertEqual(command[-3:], ["--", CANONICAL, str(destination)])
        for option in (
            "protocol.allow=never", "protocol.https.allow=always", "credential.helper=",
            "http.followRedirects=false", "http.sslVerify=true", "--no-recurse-submodules", "--template=",
        ):
            self.assertIn(option, command)
        inherited = {
            "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "credential.helper", "GIT_ASKPASS": "secret-helper",
            "GITHUB_TOKEN": "fixture", "HTTP_PROXY": "http://127.0.0.1:8123", "SSH_ASKPASS": "fixture",
        }
        with patch.dict(os.environ, inherited):
            env = _git_env(home)
        self.assertTrue(inherited.keys().isdisjoint(env))
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(env["HOME"], str(home))

        process = MagicMock()
        process.__enter__.return_value = process
        process.wait.side_effect = subprocess.TimeoutExpired(command, 1)
        with patch("app.projects.clone.Popen", return_value=process), patch("app.projects.clone._stop_clone") as stop:
            with self.assertRaisesRegex(CloneError, "did not finish"):
                _clone(CANONICAL, destination, TRUNK, home, 1)
            stop.assert_called_once_with(process)

    def test_http_route_is_authenticated_and_reports_create_or_reuse(self):
        path = "/api/v1/projects/clone"
        schema = contract_openapi()["paths"][path]["post"]
        self.assertIn("201", schema["responses"])
        self.assertIn("200", schema["responses"])
        with patch.dict(os.environ, {"GRAPHSYNC_API_TOKEN": TOKEN}), patch.object(
            app.state, "project_service", self.projects, create=True,
        ), patch("app.projects.clone._clone", side_effect=self.fixture_clone) as transport:
            self.assertEqual(asyncio.run(self.fetch(None))[0], 401)
            status, project = asyncio.run(self.fetch(TOKEN))
            self.assertEqual(status, 201, project)
            self.assertEqual(asyncio.run(self.fetch(TOKEN)), (200, project))
            transport.assert_called_once()

    async def fetch(self, token: str | None):
        headers = [(b"content-type", b"application/json")]
        if token:
            headers.append((b"authorization", f"Bearer {token}".encode()))
        sent = []

        async def receive():
            return {"type": "http.request", "body": self.request().model_dump_json().encode()}

        async def send(message):
            sent.append(message)

        await app({
            "type": "http", "method": "POST", "path": "/api/v1/projects/clone",
            "headers": headers, "query_string": b"", "scheme": "http", "http_version": "1.1",
            "client": ("127.0.0.1", 4567), "server": ("127.0.0.1", 8000),
        }, receive, send)
        return sent[0]["status"], json.loads(sent[1]["body"])
