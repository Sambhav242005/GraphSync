"""Inspect the exact model-facing message without calling an account or a live project."""

import json
from unittest import TestCase
from unittest.mock import Mock

from app.agents.harnesses import codex_json
from app.agents.local import Blocked, Replacement, bounded_prompt
from app.agents.prompt_text import prompt_text


class PromptTextTest(TestCase):
    def test_plain_source_preserves_literals_and_receipt_ids(self):
        session = Mock()
        session.turn.return_value = '{"replacement":"ok"}'
        source = 'function hello() {\n  return "こんにちは";\n}\n// ```\n'
        context = dict(task="Fix dates", acceptance=["Use local time"], files={"app.js": source},
                       inventory=["app.js"], skills={"tdd": {"hash": "internal", "text": "Write tests"}},
                       knowledge={"snapshot": "current", "base": "internal", "revision": "internal",
                                  "changed": [{"id": "fact-1", "inferred": True, "summary": "hint"}],
                                  "removed": ["fact-2"]}, turns_left=0)
        before = json.dumps(context)
        reply = codex_json(Replacement, "instructions", context, session=session)
        self.assertEqual(reply.replacement, "ok")
        _, rules, body, schema = session.turn.call_args.args
        self.assertEqual(rules, "instructions")
        self.assertEqual(schema, Replacement.model_json_schema())
        self.assertTrue(body.startswith("task: Fix dates"))
        self.assertIn("File app.js\n````\n" + source + "\n````", body)
        for expected in ("Use local time", "Write tests", "changed:", "fact-1", "removed:", "fact-2",
                         "turns_left: 0", "snapshot: current"):
            self.assertIn(expected, body)
        self.assertNotIn("internal", body)
        self.assertEqual(json.dumps(context), before)
        self.assertLess(len(body.encode()), len(json.dumps(context, ensure_ascii=False).encode()))

    def test_full_source_omits_only_duplicate_semantic_summary(self):
        knowledge = dict(changed=[
            dict(kind="semantic", id="source", path="app.js", summary="already shown"),
            dict(kind="semantic", id="other", path="tasks.js", summary="other hint"),
            dict(kind="intent.decision", id="approved", text="Keep keyboard navigation"),
        ], removed=["old"])
        body = prompt_text(dict(knowledge=knowledge, files={"app.js": "save()"}))
        for expected in ("id: source", "app.js", "save()", "other hint", "Keep keyboard navigation", "old"):
            self.assertIn(expected, body)
        self.assertNotIn("already shown", body)
        self.assertIn("already shown", str(knowledge))

    def test_chat_and_repairs_keep_order_and_content(self):
        body = prompt_text(dict(messages=[dict(role="assistant", text="Which view?"),
                                          dict(role="user", text="Today")],
                                skills={"style": {"hash": "local", "text": "Only examples"}},
                                selected_run={"verified": False}, feedback="Expected 2\nReceived 1",
                                operator_decision={"answer": "Show both"}))
        self.assertLess(body.index("Only examples"), body.index("Which view?"))
        self.assertLess(body.index("Which view?"), body.index("Today"))
        self.assertIn("answer: Show both", body)
        self.assertIn("verified: False", body)
        self.assertIn("Expected 2\nReceived 1", body)
        self.assertTrue(bounded_prompt("Fix", ("Check",), "def f(): pass").startswith("task: Fix"))

    def test_limits_and_reply_validation(self):
        session = Mock()
        for text in ("password=do-not-send", "x" * 180001):
            with self.assertRaises(Blocked):
                codex_json(Replacement, "rules", {"files": {"src": text}}, session=session)
        session.turn.assert_not_called()
        session.turn.return_value = "unstructured answer"
        with self.assertRaises(Blocked):
            codex_json(Replacement, "rules", {"task": "test"}, session=session)
