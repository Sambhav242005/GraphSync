"""Offline account boundaries. No external sign-in or model traffic."""

import json
import os
from subprocess import CompletedProcess
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from app.agents.harnesses import ADAPTERS
from app.agents.local import Blocked
from app.api.projects import harness
from app.projects.service import ProjectError


class AccountClients(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("app.agents.harnesses.shutil.which", return_value="client"))
        self.enterContext(patch.dict(os.environ, GRAPHSYNC_API_TOKEN="private", OPENAI_API_KEY="private"))
        self.runner = self.enterContext(patch("app.agents.harnesses.subprocess.run"))

    @staticmethod
    def call(name="opencode"):
        return ADAPTERS[name]("", "Fix addition", ("Sum a and b",), "function add(a,b){return a-b;}")

    @staticmethod
    def responses(*events, denied=True, code=0):
        rule = {"action": "*", "resource": "*", "effect": "deny" if denied else "allow"}
        return [
            CompletedProcess([], 0, b'[{"id":"opencode","connections":[{}]}]'),
            CompletedProcess([], 0, json.dumps([dict(id="build", permissions=[rule])]).encode()),
            CompletedProcess([], code, b"\n".join(json.dumps(event).encode() for event in events)),
        ]

    def test_standalone_text_only_and_no_inherited_keys(self):
        self.runner.side_effect = self.responses({"type": "step_start"}, {
            "type": "text", "part": {"text": json.dumps({"replacement": "function add(a,b){return a+b;}"})}},
            {"type": "step_finish"})
        self.assertIn("a+b", self.call().replacement)
        call = self.runner.call_args
        self.assertIn("--standalone", call.args[0])
        self.assertNotIn("Fix addition", " ".join(call.args[0]))
        self.assertIn(b"Fix addition", call.kwargs["input"])
        self.assertNotIn("GRAPHSYNC_API_TOKEN", call.kwargs["env"])
        self.assertNotIn("OPENAI_API_KEY", call.kwargs["env"])

    def test_fail_closed_on_permission_and_quota(self):
        self.runner.side_effect = self.responses(denied=False)
        with self.assertRaisesRegex(Blocked, "restrictions"):
            self.call()
        self.assertEqual(self.runner.call_count, 2)
        self.runner.side_effect = self.responses({"type": "tool_use"})
        with self.assertRaisesRegex(Blocked, "text-only"):
            self.call()
        self.runner.side_effect = self.responses({"type": "error", "message": "Free usage limit reached"}, code=1)
        with self.assertRaisesRegex(Blocked, "usage limit"):
            self.call()

    def test_codex_requires_chatgpt(self):
        self.runner.return_value = CompletedProcess([], 0, b"", b"API key")
        with self.assertRaisesRegex(Blocked, "ChatGPT"):
            self.call("codex")
        self.runner.assert_called_once()

    def test_hosted_and_nonlocal_denied(self):
        request = Mock()
        for host, hosted in [("127.0.0.1", "1"), ("192.0.2.1", "0")]:
            request.client.host = host
            with patch.dict(os.environ, GRAPHSYNC_HOSTED=hosted), self.assertRaises(ProjectError) as error:
                harness(uuid4(), uuid4(), Mock(), request, Mock())
            self.assertEqual(error.exception.status, 403)
        self.runner.assert_not_called()
