"""Offline service coverage plus an opt-in live local model and Docker smoke test."""

from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

from app.agents import __main__ as operator
from app.agents.local import Blocked, Replacement, check, propose
from app.db import Database
from app.projects.models import PlanDraft, ProjectRegistration, RunRequest, TaskDraft, TaskAction
from app.projects.service import ProjectError, ProjectService

REF = "refs/heads/main"
PATH = "math.js"
TEST = "math.test.cjs"
SOURCE = "function add(a, b) { return a - b; }\nmodule.exports = add;\n"
CHECK = """const assert = require('node:assert/strict');
const add = require('./math.js');
assert.equal(add(3, 5), 8);
assert.equal(add(-7, 2), -5);
"""


class LocalReview(unittest.TestCase):
    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        return run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                   cwd=self.root, env=env, check=True, capture_output=True, text=True, timeout=15).stdout.strip()

    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.root = folder / "repo"
        self.root.mkdir()
        self.git("init", "-b", "main")
        (self.root / PATH).write_text(SOURCE)
        (self.root / TEST).write_text(CHECK)
        self.git("add", ".")
        self.git("commit", "-m", "Base")
        self.db = Database(folder / "workspace.sqlite3")
        self.db.migrate()
        self.service = ProjectService(self.db)
        self.project = self.service.register(ProjectRegistration(
            repo_root=str(self.root), integration_ref=REF, goal="Math")).project.id
        self.task = uuid4()
        plan = self.service.create_plan(self.project, PlanDraft(requirements="Math", tasks=(TaskDraft(
            id=self.task, title="Fix addition", acceptance=("Return the sum of a and b",),
            planned_paths=(PATH, TEST)),)))
        approved = self.service.approve_plan(self.project, plan.id, plan.version)
        started, _ = self.service.start_run(self.project, RunRequest(
            plan_id=plan.id, expected_version=approved.version), "review")
        self.scope = started.integration_snapshot
        self.output = self.enterContext(redirect_stdout(StringIO()))

    def review(self, confirm=lambda _: True, path=PATH):
        return operator.review(self.db, self.project, self.task, path, "add", TEST, "ministral-3:3b", confirm)

    def offline(self, code=0):
        self.generate = self.enterContext(patch.object(operator, "propose", return_value=Replacement(
            replacement="function add(a,b){return a+b;}")))
        self.enterContext(patch.object(operator, "check", return_value={"exit_code": code}))

    def test_review_and_publish_preserve_dirty_checkout(self):
        self.offline()
        (self.root / PATH).write_text("dirty")
        self.assertIsNone(self.review(lambda _: False))
        self.assertEqual(self.git("branch", "--format=%(refname)"), REF)
        result = self.review()
        self.assertIn("return a+b", self.git("show", result.commit_sha + ":" + PATH))
        self.assertEqual(self.git("rev-parse", "HEAD"), self.scope.commit_sha)
        self.assertEqual((self.root / PATH).read_text(), "dirty")

    def test_unplanned_and_stale_rejected_before_model(self):
        self.offline()
        with self.assertRaises(Blocked):
            self.review(path="other.js")
        self.git("commit", "--allow-empty", "-m", "Moved")
        with self.assertRaises(ProjectError):
            self.review()
        self.generate.assert_not_called()

    def test_failure_blocks_approval(self):
        self.offline(1)
        with self.assertRaisesRegex(Blocked, "check failed"):
            self.review(lambda _: self.fail("Should not offer approval"))
        self.assertEqual(self.git("branch", "--format=%(refname)"), REF)

        summary = json.loads(self.output.getvalue().splitlines()[0])
        with Database(self.db.path).read(self.project) as repos:
            evidence = repos.evidence.get(UUID(summary["evidence_id"]))
            self.assertEqual(evidence.snapshot_id, self.scope.id)
            self.assertEqual(evidence.kind, "log")

    def test_pause_during_review(self):
        self.offline()

        def pause(_):
            task, scope = operator.ready(self.db, self.project, self.task)
            self.service.task_action(self.project, self.task, TaskAction(
                **scope.model_dump(), action="pause", expected_version=task.version))
            return True

        with self.assertRaises(Blocked):
            self.review(pause)
        self.assertEqual(self.git("branch", "--format=%(refname)"), REF)

    def test_sensitive_and_remote_inputs(self):
        with self.assertRaises(Blocked):
            propose("ministral-3:3b", "password=demo", (), "function f(){}")
        with self.assertRaises(Blocked):
            propose("remote:cloud", "Fix", (), "function f(){}")
        with self.assertRaises(Blocked):
            check("../file.js", b"", TEST, "")

    @unittest.skipUnless(os.getenv("GRAPHSYNC_LOCAL_REVIEW_SMOKE") == "1", "Local model and Docker opt-in")
    def test_live_python(self):
        source = b"def add(a,b): return a+b"
        test = ("import unittest, calc\nclass Tests(unittest.TestCase):\n"
                "    def test_sum(self): self.assertEqual(calc.add(3, 4), 7)")
        self.assertEqual(check("calc.py", source, "test_calc.py", test)["exit_code"], 0)
        with self.assertRaises(Blocked):
            check("calc.py", source, "test_calc.py", "import calc")

    @unittest.skipUnless(os.getenv("GRAPHSYNC_LOCAL_REVIEW_SMOKE") == "1", "Local model and Docker opt-in")
    def test_live(self):
        self.assertEqual(check(PATH, SOURCE.encode(), TEST, CHECK)["exit_code"], 1)
        result = self.review()
        self.assertTrue(result.created)
        self.assertEqual(self.git("rev-parse", result.branch_ref), result.commit_sha)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.scope.commit_sha)
        self.assertIn('"exit_code": 0', self.output.getvalue())
