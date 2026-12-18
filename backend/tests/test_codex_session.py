"""Offline App Server protocol and authority checks."""

from hashlib import sha256
import queue
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from app.agents.local import Blocked
from app.agents.session import CodexSession, DISABLED, _Server


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.session = CodexSession()
        self.addCleanup(self.session.close)
        self.session.thread_id = str(uuid4())
        self.session.read_source = Mock(return_value="bounded file")
        self.server = self.session.server = Mock()
        self.server.request.return_value = {"turn": {"id": "one"}}

    def turn(self, *events):
        self.server.receive.side_effect = events
        return self.session.turn({}, "instructions", "body", {})

    def event(self, method, **params):
        return dict(method=method, params=dict(threadId=self.session.thread_id, **params))

    def tool(self, **overrides):
        params = dict(turnId="one", tool="read_source", arguments={"path": "a.py"})
        params.update(overrides)
        return dict(id=7, **self.event("item/tool/call", **params))

    def test_tool_and_two_scoped_turns(self):
        for turn in ("one", "two"):
            self.server.request.return_value = {"turn": {"id": turn}}
            reply = self.turn(
                self.tool(turnId=turn),
                self.event("item/completed", turnId=turn, item=dict(type="agentMessage", text="answer")),
                self.event("item/completed", turnId="other", item=dict(type="agentMessage", text="wrong")),
                self.event("turn/completed", turn=dict(id=turn, status="completed")),
            )
            self.assertEqual(reply, "answer")
            self.assertEqual(self.server.request.call_args.args[1]["threadId"], self.session.thread_id)
            self.assertEqual(self.server.request.call_args.args[1]["environments"], [])
        self.assertEqual(self.session.reads, 2)
        self.assertEqual(self.server.send.call_args.args[0], {"id": 7, "result": {
            "success": True, "contentItems": [{"type": "inputText", "text": "bounded file"}]}})

    @patch("app.agents.session.shutil.which", return_value="codex")
    @patch("app.agents.session._Server")
    def test_routing_rejects_default_or_substituted_models(self, server, _):
        client = server.return_value.__enter__.return_value
        client.host_skills.return_value = ()
        config = dict(features=dict.fromkeys((*DISABLED, "code_mode_host"), False), web_search="disabled")
        for default in (True, False):
            client.request.side_effect = [
                {"config": config}, {"account": {"type": "chatgpt"}},
                {"data": [dict(model="example-mini", isDefault=default,
                               supportedReasoningEfforts=[dict(reasoningEffort="low")])]},
                dict(sandbox=dict(type="readOnly", networkAccess=False), approvalPolicy="never",
                     modelProvider="openai", model="different"),
            ]
            with CodexSession(routing=True) as session, self.assertRaises(Blocked):
                session.start({}, "route")
            self.assertEqual(client.request.call_args.args[0], "model/list" if default else "thread/start")
        self.assertEqual(client.request.call_args.args[1]["dynamicTools"], [])

    @patch.dict("os.environ", GRAPHSYNC_CODEX_MODEL="gpt-6.1-sol", GRAPHSYNC_CODEX_EFFORT="low")
    @patch("app.agents.session.shutil.which", return_value="codex")
    @patch("app.agents.session._Server")
    def test_explicit_coding_profile_is_confirmed_and_bound_to_turns(self, server, _):
        client = server.return_value.__enter__.return_value
        client.host_skills.return_value = ()
        thread = str(uuid4())
        config = dict(features=dict.fromkeys(DISABLED, False), web_search="disabled")
        for model, effort in (("other", "low"), ("gpt-6.1-sol", "medium"), ("gpt-6.1-sol", "low")):
            client.request.side_effect = [
                {"config": config}, {"account": {"type": "chatgpt"}},
                dict(sandbox=dict(type="readOnly", networkAccess=False), approvalPolicy="never",
                     thread={"id": thread}, modelProvider="openai", model=model, reasoningEffort=effort),
                {"turn": {"id": "a"}},
            ]
            client.receive.side_effect = [
                dict(method="item/completed", params=dict(threadId=thread, turnId="a",
                     item=dict(type="agentMessage", text="ok"))),
                dict(method="turn/completed", params=dict(threadId=thread, turn=dict(id="a", status="completed"))),
            ]
            with CodexSession() as session:
                if model != "gpt-6.1-sol" or effort != "low":
                    with self.assertRaises(Blocked):
                        session.start({}, "profile")
                    self.assertEqual(client.request.call_args.args[0], "thread/start")
                    continue
                self.assertEqual(session.turn({}, "profile", "body", {}), "ok")
                params = client.request.call_args_list[-2].args[1]
                self.assertEqual(params["model"], model)
                self.assertEqual(params["config"]["model_reasoning_effort"], "low")
                self.assertEqual(client.request.call_args.args[1]["effort"], "low")

    def test_usage_only_from_the_current_turn(self):
        self.assertIsNone(self.session.total_tokens)
        self.turn(self.event("thread/tokenUsage/updated", turnId="one", tokenUsage={"total": {"totalTokens": 127}}),
                  self.event("thread/tokenUsage/updated", turnId="other", tokenUsage={"total": {"totalTokens": 1}}),
                  self.event("item/completed", turnId="one", item=dict(type="agentMessage", text="answer")),
                  self.event("turn/completed", turn=dict(id="one", status="completed")))
        self.assertEqual(self.session.total_tokens, 127)
        self.turn(self.event("item/completed", turnId="one", item=dict(type="agentMessage", text="answer")),
                  self.event("turn/completed", turn=dict(id="one", status="completed")))
        self.assertIsNone(self.session.total_tokens)

    def test_first_turn_counters_exclude_all_repair_hits(self):
        def complete(inputs, cached):
            usage = dict(inputTokens=inputs, cachedInputTokens=cached, outputTokens=10, totalTokens=inputs+10)
            self.turn(self.event("thread/tokenUsage/updated", turnId="one", tokenUsage={"total": usage}),
                      self.event("item/completed", turnId="one", item=dict(type="agentMessage", text="answer")),
                      self.event("turn/completed", turn=dict(id="one", status="completed")))
        complete(1200, 0)
        complete(2600, 1152)
        self.assertEqual(self.session.first_turn_usage["cached_input_tokens"], 0)
        self.assertEqual(self.session.usage["cached_input_tokens"], 1152)
        self.session.first_turn_usage = None  # An older checkpoint did not record first-turn usage.
        complete(3900, 2048)
        self.assertIsNone(self.session.first_turn_usage)

    def test_capabilities_are_not_granted_by_requests(self):
        for event in (self.tool(tool="shell"), self.tool(turnId="other"), self.tool(namespace="host"),
                      dict(self.tool(), method="item/commandExecution/requestApproval"),
                      dict(self.tool(), params=dict(self.tool()["params"], threadId="foreign"))):
            with self.assertRaises(Blocked):
                self.turn(event)
        self.session.reads = 24
        with self.assertRaises(Blocked):
            self.turn(self.tool())
        self.session.read_source.assert_not_called()
        self.server.send.assert_not_called()

    def test_failed_or_incomplete_turn_cannot_produce_a_proposal(self):
        with self.assertRaises(Blocked):
            self.turn(self.event("item/completed", turnId="one", item=dict(type="agentMessage", text="partial")),
                      self.event("turn/completed", turn=dict(id="one", status="failed")))
        with self.assertRaises(Blocked):
            self.turn(self.event("turn/completed", turn=dict(id="one", status="completed")))

    @patch("app.agents.session.shutil.which", return_value="codex")
    @patch("app.agents.session._Server")
    def test_resume_denies_account_thread_and_turn_mismatch(self, server, _):
        client = server.return_value.__enter__.return_value
        client.host_skills.return_value = ()
        config = dict(features=dict.fromkeys((*DISABLED, "code_mode_host"), False), web_search="disabled")
        thread = str(uuid4())
        identity = sha256(b"example@example.invalid").hexdigest()
        for mismatch in ("account", "thread", "turn", "active", "model", "interrupted_review"):
            client.request.side_effect = [
                {"config": config}, {"account": dict(type="chatgpt", email="example@example.invalid")},
                dict(sandbox=dict(type="readOnly", networkAccess=False), approvalPolicy="never",
                     thread={"id": str(uuid4()) if mismatch == "thread" else thread}, modelProvider="openai",
                     model="wrong" if mismatch == "model" else "test"),
                {"data": [dict(id="changed" if mismatch == "turn" else "t",
                               status="inProgress" if mismatch == "active" else "interrupted")]},
            ]
            with CodexSession() as session, self.assertRaises(Blocked):
                session.persist = Mock()
                session.resume = dict(thread=thread, model="test", turn_id="t", pending=mismatch != "interrupted_review",
                                      followup=mismatch == "interrupted_review",
                                      identity="other" if mismatch == "account" else identity)
                session.turn({}, "instructions", "body", {})
            self.assertNotIn(client.request.call_args.args[0], ("thread/start", "turn/start"))
            if mismatch == "account":
                self.assertEqual(client.request.call_args.args[0], "account/read")

    def test_host_catalog_is_scoped_and_disabled_without_config_writes(self):
        import tomllib
        from app.agents.session import _skill_override
        server = _Server.__new__(_Server)
        paths = [r'C:\a b\SKILL.md', '/d/"x"/SKILL.md']
        entry = dict(cwd="work", errors=[], skills=[dict(path=p, enabled=i == 0) for i, p in enumerate(paths)])
        server.request = Mock(return_value={"data": [entry]})
        result = server.host_skills("work")
        config = tomllib.loads(_skill_override(result))["skills"]["config"]
        self.assertEqual(config, [dict(path=p, enabled=False) for p in sorted(paths)])
        server.request.assert_called_once_with("skills/list", dict(cwds=["work"], forceReload=True))
        entry["skills"][0]["enabled"] = False
        self.assertEqual(server.host_skills("work"), ())
        for change in [dict(cwd="wrong"), dict(errors=[{}]), dict(errors=None), dict(skills=[{"path": "bad\n"}])]:
            server.request.return_value = {"data": [dict(entry, **change)]}
            with self.assertRaisesRegex(Blocked, "isolation"):
                server.host_skills("work")
        with self.assertRaisesRegex(Blocked, "limit"):
            _skill_override(["a"*25000])

    @patch("app.agents.session.shutil.which", return_value="codex")
    @patch("app.agents.session._Server")
    def test_refuse_persistent_host_skill_before_sending_prompt(self, server, _):
        client = server.return_value.__enter__.return_value
        client.request.return_value = {"config": dict(features=dict.fromkeys(DISABLED, False), web_search="disabled")}
        client.host_skills.return_value = ("host/SKILL.md",)
        with self.assertRaisesRegex(Blocked, "isolate host skills"):
            self.session.start({}, "instructions")
        self.assertEqual(server.call_count, 2)
        self.assertEqual(server.call_args.kwargs["skill_paths"], ("host/SKILL.md",))
        self.assertTrue(all(call.args[0] == "config/read" for call in client.request.call_args_list))

    def test_deadline_applies_even_to_busy_servers(self):
        server = _Server.__new__(_Server)
        server.messages = queue.Queue()
        server.messages.put({"method": "noise"})
        with self.assertRaisesRegex(Blocked, "timed out"):
            server.receive(0)

    @patch("app.agents.session.shutil.which", return_value="codex")
    @patch("app.agents.session._Server")
    def test_refuse_active_mcp_or_shell_before_thread(self, server, _):
        client = server.return_value.__enter__.return_value
        client.host_skills.return_value = ()
        for config in (
            dict(mcp_servers={"custom": {"enabled": True}}),
            dict(features={**dict.fromkeys(DISABLED, False), "shell_tool": True}, web_search="disabled"),
        ):
            client.request.return_value = {"config": config}
            with self.assertRaisesRegex(Blocked, "isolate"):
                self.session.start({}, "instructions")
        self.assertTrue(all(call.args[0] == "config/read" for call in client.request.call_args_list))

    @patch("app.agents.session.shutil.which", return_value="codex")
    @patch("app.agents.session._Server")
    def test_refuse_network_enabled_sandbox(self, server, _):
        client = server.return_value.__enter__.return_value
        client.host_skills.return_value = ()
        client.request.side_effect = [
            {"config": dict(features=dict.fromkeys(DISABLED, False), web_search="disabled")},
            {"account": {"type": "chatgpt"}},
            {"sandbox": {"type": "readOnly", "networkAccess": True}},
        ]
        with self.assertRaisesRegex(Blocked, "restricted"):
            self.session.start({}, "instructions")
        self.assertEqual(client.request.call_args.args[0], "thread/start")
        self.assertEqual(client.request.call_args.args[1]["environments"], [])
