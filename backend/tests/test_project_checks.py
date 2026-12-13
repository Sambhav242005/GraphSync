"""No external services or Docker daemon required."""

from hashlib import sha256
import io
import json
import os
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

    @patch("app.agents.project_checks.subprocess.run")
    def test_docker_cli_can_discover_windows_buildx_without_api_or_proxy_credentials(self, process):
        process.return_value = SimpleNamespace(returncode=0, stdout=b"sha256:" + b"4"*64)
        with patch.dict(os.environ, PROGRAMFILES="WindowsPrograms", GRAPHSYNC_API_TOKEN="never-export",
                        HTTPS_PROXY="not-forwarded", DOCKER_CONFIG="other-client"):
            runner.provision(["docker"], runner.discover(self.files))
        env = {k.upper(): v for k, v in process.call_args.kwargs["env"].items()}
        self.assertEqual(env.get("PROGRAMFILES"), "WindowsPrograms")
        self.assertTrue({"GRAPHSYNC_API_TOKEN", "HTTPS_PROXY", "DOCKER_CONFIG"}.isdisjoint(env))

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
            {"code": 2, "ms": 12, "output": "Error\npassword=hidden", "hash": sha256(b"Error\npassword=hidden").hexdigest()}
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

    @patch("app.agents.project_checks.subprocess.run")
    def test_forged_partial_or_inconsistent_reports_fail_closed(self, process):
        plan = runner.discover(self.files)
        ok = {"code": 0, "ms": 5, "output": "ok", "hash": sha256(b"ok").hexdigest()}
        for forged in ([ok], [dict(ok, output="fake")] * 4, [dict(ok, code=False)] * 4,
                       [dict(ok, truncated=True)] * 4, [ok] * 5, {}, ["ok"]):
            with self.subTest(report=forged):
                process.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(forged).encode())
                with self.assertRaises(runner.SetupBlocked):
                    runner.run_project(self.files, plan, "image", ["docker"])

    def test_redacts_before_tail_limits_and_distinguishes_raw_hash(self):
        from app.agents.verification import Trace
        text = "password=" + "never-expose" * 12000 + "\nTest failed"
        trace = Trace()
        trace.add("node --test", "test", 1, text)
        step, = trace.steps
        self.assertTrue(step.truncated)
        self.assertTrue(step.redacted)
        self.assertEqual(step.output_sha256, sha256(text.encode()).hexdigest())
        _, payload = trace.files[step.artifact_id]
        self.assertNotIn(b"never-expose", payload)
        self.assertIn(b"Test failed", payload)
        self.assertNotIn("never-expose", runner.CheckFailed("test", 1, text).diagnostic)

    def test_every_file_participates_in_verification(self):
        before = runner.fingerprint(self.files)
        self.assertEqual(before, runner.fingerprint(dict(reversed(self.files.items()))))
        self.files["web/index.js"] += b"\n"
        self.assertNotEqual(before, runner.fingerprint(self.files))
