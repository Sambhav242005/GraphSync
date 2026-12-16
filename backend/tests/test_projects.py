"""Exercise the authenticated ASGI API against real temporary Git repositories."""

import asyncio
import base64
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import UUID, uuid4

from app.db import Database
from app.main import app

PROJECTS = "/api/v1/projects"
TOKEN = "test-local-token"
MAIN = "refs/heads/main"
FEATURE = "refs/heads/feature"


class ProjectApiTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        work = Path(temporary.name)
        self.db_path = work / "app" / "state.sqlite3"
        settings = patch.dict(os.environ, {"GRAPHSYNC_API_TOKEN": TOKEN, "GRAPHSYNC_DB_PATH": str(self.db_path)})
        settings.start()
        self.addCleanup(settings.stop)
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        self.addAsyncCleanup(lifespan.__aexit__, None, None, None)

        self.repo = work / "repo"
        self.repo.mkdir()
        self.main_sha = await asyncio.to_thread(self.init_checkout)

    def init_checkout(self):
        self.git("init", "--initial-branch=main")
        (self.repo / "tracked.txt").write_text("original", encoding="utf-8")
        self.git("add", "tracked.txt")
        self.git("commit", "-m", "Start")
        commit = self.git("rev-parse", "HEAD")
        self.git("branch", "feature")
        return commit

    def git(self, *args):
        environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        result = subprocess.run(
            ["git", "-c", "user.name=GraphSync Test", "-c", "user.email=tests@example.invalid",
             "-C", str(self.repo), *args], check=False, text=True, capture_output=True, env=environment,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    async def request(self, method, path, *, body=None, query=None, token=TOKEN, key=None):
        headers = []
        if token is not None:
            headers.append((b"authorization", f"Bearer {token}".encode()))
        if body is not None:
            headers.append((b"content-type", b"application/json"))
        if key is not None:
            headers.append((b"idempotency-key", key.encode()))
        sent = []

        async def receive():
            return {"type": "http.request", "body": json.dumps(body).encode() if body is not None else b""}

        async def send(message):
            sent.append(message)

        await app({
            "type": "http", "method": method, "path": path, "headers": headers,
            "query_string": urlencode(query or {}).encode(), "scheme": "http",
            "http_version": "1.1", "client": ("127.0.0.1", 4567), "server": ("127.0.0.1", 8000),
        }, receive, send)
        payload = b"".join(message.get("body", b"") for message in sent[1:])
        return sent[0]["status"], json.loads(payload)

    async def register(self, **fields):
        return await self.request("POST", PROJECTS, body={
            "repo_root": str(self.repo), "integration_ref": MAIN, "goal": "Build the project", **fields,
        })

    def draft(self, *tasks):
        return {
            "requirements": "Keep the workspace scoped", "max_attempts": 2,
            "tasks": list(tasks) or [self.task()],
        }

    def task(self, **fields):
        return {"id": str(uuid4()), "title": "Implement feature", "acceptance": ["Checks pass"], **fields}

    async def approved_run(self, path, draft, key):
        status, plan = await self.request("POST", f"{path}/plans", body=draft)
        self.assertEqual(status, 201, plan)
        status, approved = await self.request(
            "POST", f"{path}/plans/{plan['id']}/approve", body={"expected_version": plan["version"]},
        )
        self.assertEqual(status, 200, approved)
        status, run = await self.request("POST", f"{path}/runs", key=key, body={
            "plan_id": plan["id"], "expected_version": approved["version"],
        })
        self.assertEqual(status, 201, run)
        return run

    async def board(self, path, scope):
        return await self.request("GET", f"{path}/tasks", query={
            "snapshot": scope["id"], "ref": scope["ref"], "commit": scope["commit_sha"],
        })

    async def test_local_api_auth_fails_closed_and_health_remains_public(self):
        status, health = await self.request("GET", "/api/v1/health", token=None)
        self.assertEqual((status, health["status"]), (200, "ok"))
        status, problem = await self.request("GET", PROJECTS, token=None)
        self.assertEqual((status, problem["code"]), (401, "authentication_required"))
        status, problem = await self.request("GET", PROJECTS, token="incorrect")
        self.assertEqual((status, problem["code"]), (403, "access_denied"))
        with patch.dict(os.environ, {"GRAPHSYNC_API_TOKEN": ""}):
            status, problem = await self.request("GET", PROJECTS)
        self.assertEqual((status, problem["code"]), (503, "api_unconfigured"))
        status, problem = await self.register(integration_ref="main")
        self.assertEqual((status, problem["code"]), (422, "invalid_request"))

    async def test_notes_anchor_the_selected_revision_without_echoing_raw_content(self):
        status, project = await self.register()
        self.assertEqual(status, 201, project)
        path = f"{PROJECTS}/{project['id']}"
        _, branches = await self.request("GET", f"{path}/branches")
        feature = next(snapshot for snapshot in branches["snapshots"] if snapshot["ref"] == FEATURE)
        body = {"snapshot_id": feature["id"], "ref": FEATURE, "commit_sha": feature["commit_sha"],
                "kind": "note", "content": "private evidence from the feature"}
        status, _ = await self.request("POST", f"{path}/notes", body=body, token=None)
        self.assertEqual(status, 401)
        status, created = await self.request("POST", f"{path}/notes", body=body)
        self.assertEqual(status, 201, created)
        self.assertEqual(created["original"]["status"], "proposed")
        self.assertNotIn("content", created["original"])
        status, duplicate = await self.request("POST", f"{path}/notes", body=body)
        self.assertEqual(status, 200, duplicate)
        self.assertEqual(duplicate["evidence"]["id"], created["evidence"]["id"])
        status, _ = await self.request("POST", f"{path}/notes", body={**body, "ref": MAIN})
        self.assertEqual(status, 409)
        with Database(self.db_path).read(UUID(project["id"])) as repos:
            original = repos.notes.get(UUID(feature["id"]), UUID(created["original"]["id"]))
            self.assertEqual(original.text(), body["content"])

    async def test_manual_checks_require_an_exact_local_revision_and_reject_commands(self):
        _, project = await self.register()
        base = f"{PROJECTS}/{project['id']}"
        _, inventory = await self.request("GET", base + "/branches")
        head, feature = inventory["snapshots"]
        url = base + "/verification"
        scope = dict(snapshot_id=head["id"], ref=head["ref"], commit_sha=head["commit_sha"])
        self.assertEqual((await self.request("POST", url, body=scope, token=None))[0], 401)
        self.assertEqual((await self.request("POST", url, body=dict(scope, argv=["pwd"])))[0], 422)
        self.assertEqual((await self.request("POST", url, body=dict(scope, ref=feature["ref"])))[0], 409)
        with patch.dict(os.environ, GRAPHSYNC_HOSTED="1"):
            self.assertEqual((await self.request("POST", url, body=scope))[0], 403)
        status, result = await self.request("POST", url, body=scope)
        self.assertEqual(status, 202, result)
        query = dict(snapshot=head["id"], ref=head["ref"], commit=head["commit_sha"])
        status, history = await self.request("GET", url, query=query)
        self.assertEqual(status, 200)
        self.assertIsNone(history["activity"])
        self.assertEqual(history["runs"][0]["state"], "blocked")
        self.assertIn("No supported", history["runs"][0]["problem"])
        self.assertEqual(self.git("status", "--porcelain"), "")

    @unittest.skipUnless(os.environ.get("GRAPHSYNC_PREVIEW_SMOKE") == "1", "Local Docker and Chromium opt-in")
    async def test_real_preview_and_scoped_png(self):
        (self.repo / "package.json").write_text(json.dumps({"name": "receipt", "version": "1.0.0",
            "scripts": {"build": "node build.js", "test": "node --test"}}))
        (self.repo / "index.html").write_text(
            "<html><head><meta name=viewport content='width=device-width,initial-scale=1'></head>"
            "<body style='background:#163e28;color:#fff'><h1>Source file</h1>"
            # Deterministic texture makes the frame payload larger than a child process pipe buffer.
            "<canvas width=256 height=192></canvas><script>"
            "const ctx=document.querySelector('canvas').getContext('2d'), pixels=ctx.createImageData(256,192);"
            "let seed=17; for(let i=0;i<pixels.data.length;i++){"
            "seed=(Math.imul(1664525,seed)+1013904223)>>>0; pixels.data[i]=i%4===3?255:seed>>>24;}"
            "ctx.putImageData(pixels,0,0);</script></body></html>")
        (self.repo / "build.js").write_text(
            "const fs=require('fs');fs.mkdirSync('dist');"
            "fs.writeFileSync('dist/index.html',fs.readFileSync('index.html','utf8').replace('Source file','Ready'));")
        (self.repo / "build.test.cjs").write_text("require('assert')(require('fs').existsSync('dist/index.html'));")
        self.git("add", ".")
        self.git("commit", "-m", "Static front end")
        _, project = await self.register()
        base = f"{PROJECTS}/{project['id']}"
        _, inventory = await self.request("GET", base + "/branches")
        head, feature = inventory["snapshots"]
        url = base + "/verification"
        scope = dict(snapshot_id=head["id"], ref=head["ref"], commit_sha=head["commit_sha"])
        status, result = await self.request("POST", url, body=scope)
        self.assertEqual(status, 202, result)
        query = dict(snapshot=head["id"], ref=head["ref"], commit=head["commit_sha"])
        _, history = await self.request("GET", url, query=query)
        record, = history["runs"]
        self.assertEqual(record["state"], "passed", record)
        self.assertEqual([s["exit_code"] for s in record["steps"] if s["kind"] != "preview"], [0, 0])
        self.assertEqual(record["commit_sha"], head["commit_sha"])
        self.assertEqual([f["device"] for f in record["frames"]], ["desktop", "tablet", "mobile"], record)
        for frame in record["frames"]:
            path = base + "/artifacts/" + frame["id"]
            status, data = await self.request("GET", path, query=dict(query, run=record["id"]))
            self.assertEqual(status, 200, data.get("message"))
            self.assertEqual(data["kind"], "png")
            raw = base64.b64decode(data["content"])
            self.assertTrue(raw.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertGreater(len(raw), 100_000)
            self.assertEqual(int.from_bytes(raw[16:20]), frame["width"])
            self.assertEqual(int.from_bytes(raw[20:24]), frame["height"])
            wrong = dict(snapshot=feature["id"], ref=feature["ref"], commit=feature["commit_sha"], run=record["id"])
            self.assertEqual((await self.request("GET", path, query=wrong))[0], 404)
        self.assertEqual(self.git("status", "--porcelain"), "")

    async def test_verification_scope_denial_and_absent_artifact(self):
        _, project = await self.register()
        path = f"{PROJECTS}/{project['id']}"
        _, inventory = await self.request("GET", path + "/branches")
        head, feature = inventory["snapshots"]
        query = dict(snapshot=head["id"], ref=head["ref"], commit=head["commit_sha"])
        url = path + "/verification"
        self.assertEqual((await self.request("GET", url, token=None, query=query))[0], 401)
        status, data = await self.request("GET", url, query=query)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["scope"]["id"], head["id"])
        self.assertEqual(data["runs"], [])
        self.assertEqual((await self.request("GET", url, query=dict(query, snapshot=feature["id"])))[0], 409)
        self.assertEqual((await self.request("GET", url, query=dict(query, candidate=str(uuid4()))))[0], 404)
        artifact = path + "/artifacts/" + str(uuid4())
        self.assertEqual((await self.request("GET", artifact, query=dict(query, run=str(uuid4()))))[0], 404)
        self.assertEqual((await self.request("GET", artifact, query=query))[0], 422)

    async def test_branch_overview_compares_pinned_commits_and_withholds_sensitive_diff(self):
        self.git("switch", "feature")
        (self.repo / "tracked.txt").write_text("feature text\n")
        (self.repo / "settings.txt").write_text("password=not-a-real-credential\n")
        (self.repo / ".env").write_text("restricted=never")
        self.git("add", ".")
        self.git("commit", "-m", "Feature")
        self.git("switch", "main")
        (self.repo / "tracked.txt").write_text("main text\n")
        self.git("commit", "-am", "Main")
        (self.repo / "tracked.txt").write_text("uncommitted local text\n")
        _, project = await self.register()
        path = f"{PROJECTS}/{project['id']}"
        _, inventory = await self.request("GET", path + "/branches")
        main, feature = [dict(snapshot_id=s["id"], ref=s["ref"], commit_sha=s["commit_sha"])
                         for s in inventory["snapshots"]]
        url = path + "/workspace"
        query = {**feature, "compare_to": main, "path": "tracked.txt"}
        self.assertEqual((await self.request("POST", url, body=query, token=None))[0], 401)
        status, info = await self.request("POST", url, body=query)
        self.assertEqual(status, 200, info)
        self.assertEqual(info["scope"]["ref"], "refs/heads/feature")
        origin, tip = info["branches"]
        self.assertEqual(origin["checkout"], "registered")
        self.assertTrue(origin["dirty"])
        self.assertEqual(tip["checkout"], "none")
        self.assertEqual((tip["ahead"], tip["behind"]), (1, 1))
        diff = info["comparison"]
        self.assertEqual(diff["common_base"], self.main_sha)
        self.assertEqual(diff["overlap"], ["tracked.txt"])
        self.assertEqual(diff["commits"][0]["sha"], feature["commit_sha"])
        self.assertEqual([f["path"] for f in diff["files"]], ["settings.txt", "tracked.txt"])
        self.assertEqual(diff["withheld"], 1)
        self.assertIn("-main text", diff["patch"])
        self.assertIn("+feature text", diff["patch"])
        self.assertNotIn("uncommitted", json.dumps(info))
        self.assertNotIn(str(self.repo), json.dumps(info))
        for name in ("settings.txt", ".env", "missing.py"):
            denied, error = await self.request("POST", url, body=dict(query, path=name))
            self.assertEqual(denied, 403, error)
            self.assertNotIn("not-a-real", json.dumps(error))
        self.assertEqual((await self.request("POST", url, body=dict(query, path="../config")))[0], 422)
        self.assertEqual((await self.request("POST", url, body=dict(query, compare_to={**main,
            "snapshot_id": feature["snapshot_id"]})))[0], 409)
        self.git("commit", "-am", "Changed target")
        self.assertEqual((await self.request("POST", url, body=query))[0], 409)
        self.assertEqual((self.repo / "tracked.txt").read_text(), "uncommitted local text\n")

    async def test_registration_pins_explicit_branch_and_preserves_dirty_checkout(self):
        (self.repo / "tracked.txt").write_text("staged", encoding="utf-8")
        self.git("add", "tracked.txt")
        (self.repo / "tracked.txt").write_text("unstaged", encoding="utf-8")
        (self.repo / "untracked.txt").write_text("untracked", encoding="utf-8")
        index = (self.repo / ".git" / "index").read_bytes()
        status, problem = await self.register(integration_ref="refs/heads/missing")
        self.assertEqual((status, problem["code"]), (422, "invalid_integration_ref"))
        status, project = await self.register(integration_ref=FEATURE)
        self.assertEqual(status, 201, project)
        self.assertEqual(project["integration_ref"], FEATURE)
        self.assertEqual(await self.register(integration_ref=FEATURE), (200, project))
        self.assertEqual((await self.request("GET", PROJECTS))[1], [project])
        status, branches = await self.request("GET", f"{PROJECTS}/{project['id']}/branches")
        self.assertEqual(status, 200, branches)
        self.assertTrue(branches["human_checkout_dirty"])
        self.assertEqual([item["ref"] for item in branches["snapshots"]], [FEATURE, MAIN])
        self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)
        self.assertEqual((self.repo / "tracked.txt").read_text(encoding="utf-8"), "unstaged")
        self.assertEqual(self.git("symbolic-ref", "HEAD"), MAIN)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.main_sha)

    async def test_missing_harness_uses_codex_and_explicit_task_choice_survives(self):
        status, project = await self.register()
        self.assertEqual(status, 201)
        path = f"{PROJECTS}/{project['id']}"
        defaults, chosen = self.task(), self.task(harness="ollama")
        run = await self.approved_run(path, self.draft(defaults, chosen), "codex-default")
        expected = {defaults["id"]: "codex", chosen["id"]: "ollama"}
        self.assertEqual({t["id"]: t["harness"] for t in run["tasks"]}, expected)
        status, board = await self.board(path, run["integration_snapshot"])
        self.assertEqual(status, 200)
        self.assertEqual({t["id"]: t["harness"] for t in board["tasks"]}, expected)

    async def test_run_requires_approval_and_replays_concurrent_same_key(self):
        status, project = await self.register()
        self.assertEqual(status, 201, project)
        path = f"{PROJECTS}/{project['id']}"
        first, second = self.task(), self.task()
        first["dependency_ids"] = [second["id"]]
        second["dependency_ids"] = [first["id"]]
        status, problem = await self.request("POST", f"{path}/plans", body=self.draft(first, second))
        self.assertEqual((status, problem["code"]), (409, "dependency_cycle"))
        second.pop("dependency_ids")
        status, plan = await self.request("POST", f"{path}/plans", body=self.draft(first, second))
        self.assertEqual(status, 201, plan)
        body = {"plan_id": plan["id"], "expected_version": plan["version"]}
        status, problem = await self.request("POST", f"{path}/runs", key="once", body=body)
        self.assertEqual((status, problem["code"]), (409, "plan_not_approved"))
        with Database(self.db_path).read(UUID(project["id"])) as repos:
            self.assertEqual((repos.runs.list(), repos.tasks.list(), repos.events.after()), ([], [], []))

        plan_path = f"{path}/plans/{plan['id']}"
        status, edited = await self.request(
            "PATCH", plan_path, body={"expected_version": 1, "draft": self.draft(first, second)},
        )
        self.assertEqual((status, edited["version"]), (200, 2))
        status, problem = await self.request("POST", f"{plan_path}/approve", body={"expected_version": 1})
        self.assertEqual((status, problem["code"]), (409, "version_conflict"))
        status, approved = await self.request("POST", f"{plan_path}/approve", body={"expected_version": 2})
        self.assertEqual((status, approved["version"]), (200, 3))
        body["expected_version"] = approved["version"]
        status, problem = await self.request("POST", f"{path}/runs", body=body)
        self.assertEqual((status, problem["code"]), (422, "invalid_request"))

        one, two = await asyncio.gather(*(
            self.request("POST", f"{path}/runs", key="once", body=body) for _ in range(2)
        ))
        self.assertCountEqual([one[0], two[0]], [200, 201])
        self.assertEqual(one[1]["run"]["id"], two[1]["run"]["id"])
        self.assertEqual(one[1]["integration_snapshot"]["commit_sha"], self.main_sha)
        self.assertCountEqual([task["execution_state"] for task in one[1]["tasks"]], ["ready", "queued"])
        status, problem = await self.request("POST", f"{path}/runs", key="another", body=body)
        self.assertEqual((status, problem["code"]), (409, "run_exists"))
        status, problem = await self.request("POST", f"{path}/runs", key="once", body={
            **body, "expected_version": 2,
        })
        self.assertEqual((status, problem["code"]), (409, "idempotency_conflict"))
        with Database(self.db_path).read(UUID(project["id"])) as repos:
            self.assertEqual((len(repos.runs.list()), len(repos.tasks.list())), (1, 2))

    async def test_board_is_branch_scoped_and_rejects_snapshot_mismatch(self):
        status, project = await self.register()
        self.assertEqual(status, 201, project)
        path = f"{PROJECTS}/{project['id']}"
        await self.approved_run(path, self.draft(
            self.task(title="Main task", target_ref=MAIN), self.task(title="Feature task", target_ref=FEATURE),
        ), "board-seed")
        status, inventory = await self.request("GET", f"{path}/branches")
        self.assertEqual(status, 200, inventory)
        main, feature = inventory["snapshots"]
        for snapshot, title in [(main, "Main task"), (feature, "Feature task")]:
            status, board = await self.board(path, snapshot)
            self.assertEqual((status, board["mode"], board["scope"]), (200, "live", snapshot))
            self.assertEqual([task["title"] for task in board["tasks"]], [title])
        status, problem = await self.board(path, {**feature, "id": main["id"]})
        self.assertEqual((status, problem["code"]), (409, "snapshot_changed"))
        status, problem = await self.board(f"{PROJECTS}/{uuid4()}", main)
        self.assertEqual((status, problem["code"]), (404, "project_not_found"))

        self.git("commit", "--allow-empty", "-m", "Move main")
        status, problem = await self.board(path, main)
        self.assertEqual((status, problem["code"]), (409, "snapshot_changed"))
        self.assertEqual((await self.board(path, feature))[0], 200)

    async def test_task_actions_use_scheduler_validation_and_current_version(self):
        _, project = await self.register()
        path = f"{PROJECTS}/{project['id']}"
        run = await self.approved_run(path, self.draft(), "actions-seed")
        task = run["tasks"][0]
        actions = f"{path}/tasks/{task['id']}/actions"
        _, inventory = await self.request("GET", f"{path}/branches")
        main, feature = inventory["snapshots"]
        scope = {"snapshot_id": main["id"], "ref": main["ref"], "commit_sha": main["commit_sha"]}
        status, problem = await self.request("POST", actions, body={
            "action": "pause", "expected_version": task["version"],
            "snapshot_id": feature["id"], "ref": feature["ref"], "commit_sha": feature["commit_sha"],
        })
        self.assertEqual((status, problem["code"]), (409, "scope_mismatch"))
        status, problem = await self.request("POST", actions, body={
            "action": "retry", "expected_version": task["version"], **scope,
        })
        self.assertEqual((status, problem["code"]), (409, "invalid_transition"))
        status, paused = await self.request("POST", actions, body={
            "action": "pause", "expected_version": task["version"], **scope,
        })
        self.assertEqual((status, paused["execution_state"]), (200, "paused"))
        status, problem = await self.request("POST", actions, body={
            "action": "resume", "expected_version": task["version"], **scope,
        })
        self.assertEqual((status, problem["code"]), (409, "version_conflict"))
        self.git("commit", "--allow-empty", "-m", "Change selected snapshot")
        status, problem = await self.request("POST", actions, body={
            "action": "resume", "expected_version": paused["version"], **scope,
        })
        self.assertEqual((status, problem["code"]), (409, "snapshot_changed"))
