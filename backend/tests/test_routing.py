"""Routine System 1 coverage uses only in-memory candidates and mocked providers."""

import json
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from app.agents.context import instructions
from app.agents.local import Blocked
from app.agents.routing import Choice, route
from app.integrations.ollama import ModelReply, ModelUnavailable

FILES = (("math.js", "math.js"), ("theme.css", "theme.css"), ("math.test.js", "math.test.js"))
SKILLS = {
    "skills/style/SKILL.md": SimpleNamespace(name="style", purpose="layout", content_hash="a"),
    "skills/math/SKILL.md": SimpleNamespace(name="math", purpose="arithmetic", content_hash="b"),
}


class RoutingTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, GRAPHSYNC_SYSTEM1="codex"))
        self.session = self.enterContext(patch("app.agents.routing.CodexSession"))
        self.session.return_value.__enter__.return_value.model = "example-mini"
        self.session.return_value.__enter__.return_value.total_tokens = 214
        self.call = self.enterContext(patch("app.agents.routing.codex_json"))

    @patch("app.integrations.ollama.OllamaProvider.choice")
    def test_work_routing_separates_implementation_from_test_acceptance(self, choice):
        choice.return_value = ModelReply({"choice": "implement"}, "d1:latest", 1, 76, 0)
        title = "Support quoted lists"
        with patch.dict(os.environ, GRAPHSYNC_SYSTEM1="ollama"):
            result = route("work", title + " Parse quoted records. Add pytest coverage. CI runs tests.",
                           work_title=title)
        question, labels = choice.call_args.args
        self.assertIn("Parse quoted records", question)
        self.assertNotIn("pytest", question)
        self.assertNotIn("add_tests", labels)
        self.assertEqual((result.trace.mode, result.trace.route), ("model", "implement"))

    def test_bounded_metadata_and_pinned_choices(self):
        self.call.return_value = Choice(selected_ids=["debug", "f2", "f0", "s0", "read_source"])
        focus = route("work", "fix arithmetic", candidates=FILES, skills=SKILLS)
        self.assertEqual(focus.trace.mode, "model")
        self.assertEqual(focus.trace.provider_tokens, 214)
        self.assertEqual(focus.trace.model, "example-mini")
        self.assertEqual(focus.context, ("math.test.js", "math.js"))
        self.assertEqual(focus.pins, {"skills/math/SKILL.md": "b"})
        self.assertEqual(focus.trace.tools, ("read_source",))
        self.session.assert_called_once_with(routing=True)
        self.call.assert_called_once()
        self.assertNotIn("SKILL.md", json.dumps(self.call.call_args.args[2]))

    def test_model_route_and_local_skill_match_are_distinct(self):
        self.call.return_value = Choice(selected_ids=["create_task"])
        skill = SimpleNamespace(name="arithmetic", purpose="Work with sums", content_hash="pin")
        focus = route("chat", "Create a new task to return the sum", skills={"math": skill})
        self.assertEqual(focus.trace.mode, "model")
        self.assertEqual(focus.trace.skill_source, "local")
        self.assertEqual(focus.pins, {"math": "pin"})
        self.assertEqual(route("chat", "Create a new task to fix CSS", skills={"math": skill}).pins, {})

    def test_tool_filter_and_branch_local_ids(self):
        self.call.return_value = Choice(selected_ids=["check_status", "t1"])
        focus = route("chat", "How is the build?", candidates=(("uuid-a", "one"), ("uuid-b", "two")))
        self.assertEqual(focus.context, ("uuid-b",))
        self.assertEqual(focus.trace.tools, ())
        self.assertNotIn("uuid-", str(self.call.call_args.args[2]))
        self.call.return_value = Choice(selected_ids=["implement", "f0"])
        self.assertEqual(route("work", "task", candidates=FILES).trace.tools, ())

    def test_refuses_unoffered_duplicate_and_ambiguous_decisions(self):
        for ids in (["debug", "shell"], ["debug", "f99"], ["fix_build"], ["debug", "debug"],
                    ["debug", "refactor"], ["f0"], [], ["implement", "s9"]):
            with self.subTest(ids=ids):
                self.call.return_value = Choice(selected_ids=ids)
                focus = route("work", "fix arithmetic", candidates=FILES, skills=SKILLS)
                self.assertEqual(focus.trace.mode, "fallback")
                self.assertIsNone(focus.trace.model)
                self.assertNotIn("shell", focus.trace.tools)
                self.assertEqual(focus.pins, {"skills/math/SKILL.md": "b"})
        self.call.return_value = Choice(selected_ids=["answer", "read_source"])
        self.assertEqual(route("chat", "hey").trace.mode, "fallback")

    def test_local_or_sensitive_never_reaches_provider(self):
        with patch.dict(os.environ, GRAPHSYNC_SYSTEM1="local"):
            self.assertEqual(route("work", "fix this").trace.mode, "fallback")
        focus = route("chat", "password=do-not-share")
        self.assertEqual(focus.trace.mode, "fallback")
        self.call.assert_not_called()
        self.session.assert_not_called()

    def test_unavailable_provider_and_repair_handoff(self):
        self.call.side_effect = Blocked("provider details")
        failure = route("repair", "npm run build failed", candidates=FILES)
        self.assertEqual(failure.trace.route, "fix_build")
        self.assertEqual(failure.trace.reason, "provider_error")
        self.assertEqual(failure.trace.tools, ())
        self.assertNotIn("provider details", repr(failure))
        self.assertEqual(self.call.call_count, 1)

    @patch("app.integrations.ollama.OllamaProvider.choice")
    def test_ollama_chooses_only_phase_route_with_local_candidates(self, choice):
        choice.return_value = ModelReply({"choice": "add_tests"}, "d1:latest", 1, 74, 0)
        with patch.dict(os.environ, GRAPHSYNC_SYSTEM1="ollama"):
            focus = route("work", "add tests for arithmetic", candidates=FILES, skills=SKILLS, allow_read=False)
        choice.assert_called_once()
        question, criteria = choice.call_args.args
        self.assertEqual(question, "add tests for arithmetic")
        self.assertEqual(set(criteria), {"implement", "debug", "refactor", "add_tests", "abstain"})
        self.assertNotIn("math.js", str(criteria))
        self.assertEqual(focus.trace.model, "d1:latest")
        self.assertEqual(focus.trace.provider_tokens, 74)
        self.assertEqual(focus.trace.route, "add_tests")
        self.assertEqual(focus.trace.reason, "ollama_local_choice")
        self.assertEqual(focus.trace.skill_source, "local")
        self.assertEqual(focus.pins, {"skills/math/SKILL.md": "b"})
        self.assertEqual(focus.context, tuple(path for path, _ in FILES))
        self.assertEqual(focus.trace.tools, ())
        self.session.assert_not_called()

    @patch("app.integrations.ollama.OllamaProvider.choice")
    def test_local_work_labels_cover_mixed_ui_fix_and_regression_test(self, choice):
        choice.return_value = ModelReply({"choice": "debug"}, "d1:latest", 1, 276, 0)
        with patch.dict(os.environ, GRAPHSYNC_SYSTEM1="ollama"):
            focus = route("work", "Fix keyboard access and layout. Add regression tests.",
                          candidates=FILES, local_limit=2)
        _, labels = choice.call_args.args
        self.assertIn("accessibility", labels["debug"])
        self.assertIn("tests only", labels["add_tests"])
        self.assertIn("abstain", labels)
        self.assertEqual(focus.context, ("math.js", "theme.css"))
        self.assertEqual(focus.trace.route, "debug")
        self.assertEqual(focus.trace.context_count, 2)
        self.assertEqual(focus.trace.tools, ("read_source",))
        self.session.assert_not_called()

    @patch("app.integrations.ollama.OllamaProvider.choice")
    def test_ollama_fallback_never_calls_codex_or_trusts_foreign_ids(self, choice):
        with patch.dict(os.environ, GRAPHSYNC_SYSTEM1="ollama"):
            self.assertEqual(route("chat", "password=do-not-share").trace.reason, "sensitive_input")
            choice.assert_not_called()
            for name in ("abstain", "read_source", "s0", "f0", "check_status"):
                choice.return_value = ModelReply({"choice": name}, "d1:latest", 1, None, 0)
                focus = route("work", "fix this", candidates=FILES, skills=SKILLS, allow_read=False)
                self.assertEqual(focus.trace.mode, "fallback")
                self.assertIsNone(focus.trace.provider_tokens)
                self.assertEqual(focus.trace.tools, ())
                self.assertFalse(focus.pins)
                self.assertEqual(focus.trace.route, "debug")
            choice.side_effect = ModelUnavailable("private provider details")
            trace = route("repair", "build failed").trace
            self.assertEqual(trace.reason, "ollama_provider_error")
            self.assertEqual(trace.route, "fix_build")
            self.assertNotIn("private", str(trace))
            self.assertEqual(choice.call_count, 6)
            with patch.dict(os.environ, GRAPHSYNC_OLLAMA_DECISION_MODEL="bad tag"):
                self.assertEqual(route("work", "test").trace.reason, "ollama_provider_error")
            self.assertEqual(choice.call_count, 6)
        self.call.assert_not_called()
        self.session.assert_not_called()

    def test_catalog_limit_before_provider(self):
        self.call.return_value = Choice(selected_ids=["implement"])
        route("work", "change", candidates=tuple((str(i), str(i)) for i in range(1000)))
        self.assertEqual(len(self.call.call_args.args[2]["candidates"]["files"]), 48)

    @patch("app.agents.context.SkillScopeRequest")
    @patch("app.agents.context.SkillService")
    def test_revoked_or_changed_skill_cannot_load(self, service, _):
        scope = SimpleNamespace(snapshot_id="s", ref="r", commit_sha="c")
        entry = SimpleNamespace(enabled=False, review_required=False, content_hash="b")
        service.return_value.detail.return_value.entry = entry
        for enabled, current in ((False, "b"), (True, "new")):
            entry.enabled, entry.content_hash = enabled, current
            with self.assertRaises(Blocked):
                instructions(MagicMock(), None, scope, {"skills/math/SKILL.md": "b"})
