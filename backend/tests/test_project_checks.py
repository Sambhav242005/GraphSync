"""No external services or Docker daemon required."""

import io
import json
import tarfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.agents import project_checks as runner
from app.agents.local import Blocked
from app.agents.repository import Edit, apply_edits


class ProjectChecks(unittest.TestCase):
    def setUp(self):
        self.files = {
            "web/package.json": json.dumps({
                "scripts": {"preinstall": "must-not-install", "build": "custom-build", "test": "custom-test"},
                "dependencies": {"is-number": "7.0.0"},
            }).encode(),
            "web/index.js": b"private-code",
            "api/requirements.txt": b"pytest==8.3.5",
            "api/tests/test_app.py": b"def test_one(): assert True",
        }

    def test_setup_only_receives_metadata(self):
        plan = runner.discover(self.files)
        self.assertEqual([kind for _, kind, _ in plan.commands], ["build", "build", "test", "test"])
        self.assertIn(("web/", "build", ["npm", "run", "build"]), plan.commands)
        self.assertIn(("web/", "test", ["npm", "test"]), plan.commands)
        self.assertIn(("api/", "test", [".venv/bin/python", "-m", "pytest", "-q"]), plan.commands)
        self.assertIn("--ignore-scripts", plan.installs[-1][1])
        context = runner.build_context(plan)
        self.assertNotIn(b"must-not-install", context)
        self.assertNotIn(b"private-code", context)
        with tarfile.open(fileobj=io.BytesIO(context)) as archive:
            self.assertNotIn("web/index.js", archive.getnames())

    def test_external_sources_and_modified_manifests_fail_closed(self):
        for name, text in [
            ("requirements.txt", "--extra-index-url http://example.invalid"),
            ("package.json", '{"dependencies":{"tool":"git+https://example.invalid/tool"}}'),
            ("package-lock.json", '{"lockfileVersion":3,"packages":{"":{},"node_modules/x":{"resolved":"file:../x"}}}'),
            ("uv.lock", '[[package]]\nsource={registry="https://example.invalid"}'),
        ]:
            files = {name: text.encode()}
            if "lock" in name:
                files["package.json" if name.startswith("package") else "pyproject.toml"] = b"{}"
            with self.subTest(name=name), self.assertRaises(Blocked):
                runner.discover(files)
            with self.assertRaises(Blocked):
                apply_edits({}, set(), {}, [Edit(path=name, before="", after=text)])

    @patch("app.agents.project_checks.subprocess.run")
    def test_offline_no_host_mount_and_exit_status(self, process):
        plan = runner.discover(self.files)
        process.return_value = SimpleNamespace(returncode=0, stdout=json.dumps([
            {"code": 2, "ms": 12, "output": "Error\npassword=hidden", "hash": "a"*64}
        ]).encode())
        with self.assertRaises(runner.CheckFailed) as error:
            runner.run_project(self.files, plan, "image", ["docker"])
        self.assertEqual(error.exception.code, 2)
        self.assertNotIn("hidden", error.exception.diagnostic)
        args = process.call_args.args[0]
        self.assertIn("--network=none", args)
        self.assertIn("--cap-drop=ALL", args)
        self.assertNotIn("--mount", args)
        self.assertNotIn("-v", args)
        self.assertIn("--user=1000:1000", args)

    def test_every_file_participates_in_verification(self):
        before = runner.fingerprint(self.files)
        self.assertEqual(before, runner.fingerprint(dict(reversed(self.files.items()))))
        self.files["web/index.js"] += b"\n"
        self.assertNotEqual(before, runner.fingerprint(self.files))
