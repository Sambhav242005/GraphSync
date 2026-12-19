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

    def test_cross_session_prefix_contains_only_selected_sources_and_approved_skills(self):
        base = dict(skills={"reviewed": {"text": "Approved content"}}, turns_left=9)
        a = prompt_text(dict(base, task="First", routing_hint="Code", files={"z.py": "run()", "a.py": "load()"},
                             knowledge={"snapshot": "old"}))
        b = prompt_text(dict(base, task="Second", files={"a.py": "load()", "z.py": "run()"},
                             routing_hint="Debug", knowledge={"snapshot": "new"}))
        self.assertEqual(a.split("task:")[0], b.split("task:")[0])
        self.assertIn("Approved content", a.split("task:")[0])
        self.assertIn("run()", b.split("task:")[0])
        c = prompt_text(dict(task="Third", routing_hint="Code", turns_left=9, files={"a.py": "load()"}))
        self.assertNotIn("Approved content", c)
        self.assertNotIn("run()", c)
        self.assertNotIn("old", b)
        self.assertNotIn("First", b)

    def test_stable_worker_prefix_and_delta(self):
        data = dict(task="Implement", turns_left=9, routing_hint="Code", files={"main.py": "def run(): pass"})
        first = prompt_text(dict(data, knowledge={"snapshot": "one"}))
        second = prompt_text(dict(data, knowledge={"snapshot": "two"}))
        self.assertEqual(first.split("snapshot:")[0], second.split("snapshot:")[0])
        self.assertIn("def run", first.split("snapshot:")[0])
        repair = prompt_text(dict(data, continuation=True, files={}, added_paths=["new.py"],
                                  knowledge={"snapshot": "two", "removed": ["id-7"]},
                                  operator_decision="review", feedback="expected 3"))
        self.assertNotIn("task:", repair)
        self.assertNotIn("new.py", repair)
        for text in ("expected 3", "id-7", "review"):
            self.assertIn(text, repair)

    def test_invalid_usage_and_compact_failure_safety(self):
        from app.agents.repairs import compact_failure
        from app.agents.session import token_breakdown
        self.assertIsNone(token_breakdown({"totalTokens": 20}))
        counts = dict(totalTokens=110, inputTokens=100, outputTokens=10, cachedInputTokens=88)
        self.assertEqual(token_breakdown(counts)["uncached_input_plus_output"], 22)
        self.assertIsNone(token_breakdown(dict(counts, cachedInputTokens=101)))
        output = "=== FAILURES ===\ntest_a.py:30\nE  Value mismatch\n=== short test summary info ===\nFAILED test_a - Value mismatch\n"
        compact = compact_failure(output)
        self.assertEqual(compact.count("Value mismatch"), 1)
        self.assertIn("FAILED test_a", compact)
        self.assertIn("test_a.py:30", compact)
        self.assertEqual(compact_failure(output[20:]), output[20:])

    def test_compact_complete_pytest_failures_after_clipped_traceback(self):
        from app.agents.repairs import compact_failure

        head = "clipped\n=== short test summary info ===\n"
        detail = ("AssertionError: assert [1] == [2]\n  At index 0 diff: 1 != 2\n"
                  "  Full diff:\n    [\n    + 1,\n    - 2,\n    ]\n")
        output = (head + "FAILED a.py::test_a - " + detail + "FAILED b.py::test_b - " + detail
                  + "FAILED c.py::test_c - Failed: did not raise\n3 failed, 2 passed in 0.02s\n")
        compact = compact_failure(output)
        for text in ("a.py::test_a", "b.py::test_b", "c.py::test_c", "did not raise"):
            self.assertIn(text, compact)
        self.assertEqual(compact.count("At index 0 diff: 1 != 2"), 1)
        self.assertNotIn("Full diff", compact)
        self.assertEqual(compact_failure(compact), compact)
        for unsafe in (output[:-8], output.replace("3 failed", "4 failed"),
                       output.replace("At index", "Missing index"), output.replace("Failed:", "TypeError:")):
            self.assertEqual(compact_failure(unsafe), unsafe)

    def test_worker_uses_plain_response_but_still_requires_complete_typed_edits(self):
        from app.agents.repository import WorkerTurn

        session = Mock()
        context = {"task": "Fix the sum"}
        valid = dict(reads=[], question="", edits=[dict(path="sum.py", before="a-b", after="a+b")])
        session.turn.return_value = json.dumps(valid)
        reply = codex_json(WorkerTurn, "rules", context, session=session)
        self.assertEqual(reply.edits[0].after, "a+b")
        self.assertIsNone(session.turn.call_args.args[-1])
        for invalid in ("some text", json.dumps({**valid, "edits": [{"path": "sum.py"}]}),
                        json.dumps({**valid, "shell": "command"})):
            session.turn.return_value = invalid
            with self.assertRaises(Blocked):
                codex_json(WorkerTurn, "rules", context, session=session)
        with self.assertRaises(Blocked):
            codex_json(Replacement, "rules", context, session=session)
        self.assertEqual(session.turn.call_args.args[-1], Replacement.model_json_schema())

    def test_limits_and_reply_validation(self):
        session = Mock()
        for text in ("password=do-not-send", "x" * 180001):
            with self.assertRaises(Blocked):
                codex_json(Replacement, "rules", {"files": {"src": text}}, session=session)
        session.turn.assert_not_called()
        session.turn.return_value = "unstructured answer"
        with self.assertRaises(Blocked):
            codex_json(Replacement, "rules", {"task": "test"}, session=session)
