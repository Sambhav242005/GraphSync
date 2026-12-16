"""Offline tests for the hosted provider, key store and bounded chatbot."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.security import HTTPAuthorizationCredentials
from pydantic import SecretStr

from app.api.projects import authenticate
from app.api.settings_api import get_models, delete_models, save_models, test_models, chat as chat_route, router
from app.chat.types import ChatMessage, ChatRequest, ToolOutcome, ToolScopeDenied
from app.contracts.domain import Project, Snapshot
from app.db.database import Database
from app.db.operator_settings import SecretStore
from app.integrations.openai_compatible import (
    OpenAICompatibleProvider, ProviderUnavailable, validate_base_url,
)
from app.providers.hosted import HostedModelService
from app.providers.settings import ModelSettingsInput
from app.projects.service import ProjectError

_KEY = "sk-test-secret-1234"
_HINT = "1234"


def _completion(content: str = "", calls: tuple[tuple[str, str, str], ...] = (), tokens: tuple[int, int] = (10, 2)) -> dict:
    return {
        "model": "gpt-test",
        "choices": [{
            "message": {
                "content": content,
                "tool_calls": [
                    {"id": identifier, "type": "function",
                     "function": {"name": name, "arguments": arguments}}
                    for identifier, name, arguments in calls
                ],
            },
            "finish_reason": "tool_calls" if calls else "stop",
        }],
        "usage": {"prompt_tokens": tokens[0], "completion_tokens": tokens[1]},
    }


class FakeTransport:
    def __init__(self, *replies: object) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[str, str, dict, int]] = []

    def __call__(self, method: str, path: str, payload: dict, timeout: int) -> dict:
        self.calls.append((method, path, payload, timeout))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class RecordingExecutor:
    def __init__(self, outcome: ToolOutcome | None = None, error: Exception | None = None) -> None:
        self.calls: list[tuple[str, dict, Snapshot]] = []
        self.outcome = outcome or ToolOutcome(status="ok", summary="1 match")
        self.error = error

    def __call__(self, name: str, arguments: dict, scope: Snapshot) -> ToolOutcome:
        self.calls.append((name, arguments, scope))
        if self.error is not None:
            raise self.error
        return self.outcome


class HostedChatTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.temporary.name) / "factory.sqlite3")
        self.database.migrate()
        self.scope = Snapshot(
            id=uuid4(), project_id=uuid4(), ref="refs/heads/main", commit_sha="a" * 40,
            graph_revision=1, state="ready",
        )
        self.transport = FakeTransport()
        self.executor = RecordingExecutor()
        self.project = Project(
            id=self.scope.project_id, repo_root=self.temporary.name,
            integration_ref="refs/heads/main", goal="test", policy_version=1,
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _service(self, *, executor=None, validator=None) -> HostedModelService:
        return HostedModelService(
            self.database, transport=self.transport,
            scope_validator=validator or (lambda request: self.scope),
            tool_executor=executor or self.executor, allow_nonloopback=False,
        )

    def _configure(self, service: HostedModelService) -> None:
        service.save(ModelSettingsInput(
            provider="openai-compatible", base_url="http://127.0.0.1:11434",
            model="gpt-test", api_key=_KEY,
        ))

    @staticmethod
    def _request(max_rounds: int = 3) -> ChatRequest:
        return ChatRequest(
            snapshot_id=uuid4(), ref="refs/heads/main", commit_sha="a" * 40,
            messages=(ChatMessage(role="user", content="Where is auth?"),), max_rounds=max_rounds,
        )

    def test_probe_and_settings_never_expose_the_key(self) -> None:
        self.transport.replies.append(_completion("OK", tokens=(1, 1)))
        service = self._service()
        view = service.save(ModelSettingsInput(
            provider="openai-compatible", base_url="http://127.0.0.1:11434",
            model="gpt-test", api_key=_KEY,
        ))
        self.assertTrue(view.configured)
        self.assertEqual(view.key_hint, _HINT)
        self.assertNotIn(_KEY, json.dumps(view.model_dump(mode="json")))
        self.assertNotIn(_KEY, repr(view))
        probe = service.probe()
        self.assertTrue(probe.ok)
        self.assertEqual(probe.detail, "ok")
        self.assertEqual([call[1] for call in self.transport.calls], ["/chat/completions"])
        self.assertEqual(self.transport.calls[0][3], 30)

    def test_key_store_is_outside_the_database_and_never_in_rows(self) -> None:
        service = self._service()
        store = SecretStore(self.database.path)
        self.assertEqual(store.path.parent, self.database.path.parent)
        self.assertEqual(store.path.suffix, ".key")
        service.save(ModelSettingsInput(
            provider="openai-compatible", base_url="http://127.0.0.1:11434",
            model="gpt-test", api_key=_KEY,
        ))
        self.assertTrue(store.path.exists())
        with self.database.read(UUID(int=0)) as repos:
            columns = {row["name"] for row in repos.connection.execute("PRAGMA table_info(operator_settings)")}
        self.assertNotIn("api_key", columns)
        self.assertNotIn("key", columns)
        cleared = service.delete()
        self.assertFalse(cleared.configured)
        self.assertIsNone(cleared.key_hint)
        self.assertFalse(store.path.exists())
        if os.name == "posix":
            self.assertEqual(store.path.stat().st_mode & 0o077, 0)

    def test_provider_origin_validation_and_no_redirects(self) -> None:
        self.assertEqual(validate_base_url("http://127.0.0.1:11434").host, "127.0.0.1")
        with self.assertRaises(ProviderUnavailable):
            validate_base_url("https://api.example.com")
        self.assertTrue(validate_base_url("https://api.example.com", allow_nonloopback=True).tls)
        with self.assertRaises(ProviderUnavailable):
            validate_base_url("http://api.example.com", allow_nonloopback=True)
        with self.assertRaises(ProviderUnavailable):
            validate_base_url("http://127.0.0.1:11434/v1")
        with self.assertRaises(ProviderUnavailable):
            validate_base_url("http://user:pass@127.0.0.1:11434")

        class _Response:
            status = 302

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, _amount: int) -> bytes:
                raise AssertionError("A redirect body must never be read")

        class _Connection:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def request(self, *_args, **_kwargs):
                return None

            def close(self):
                return None

            def getresponse(self):
                return _Response()

        provider = OpenAICompatibleProvider(
            base_url="http://127.0.0.1:11434", model="gpt-test",
            api_key=SecretStr(_KEY),
        )
        with patch("app.integrations.openai_compatible.HTTPConnection", return_value=_Connection()):
            self.assertEqual(provider.probe().detail, "provider_rejected")

    def test_body_cap_without_network(self) -> None:
        provider = OpenAICompatibleProvider(
            base_url="http://127.0.0.1:11434", model="gpt-test",
            api_key=SecretStr(_KEY), transport=FakeTransport({}),
        )
        with self.assertRaises(ProviderUnavailable):
            provider.complete(({"role": "user", "content": "x" * (300 * 1024)},), None, max_tokens=8)

    def test_tool_loop_returns_typed_calls_and_aggregated_usage(self) -> None:
        self.transport.replies.extend([
            _completion("", (("call-1", "lookup_symbol", json.dumps({"query": "auth"})),)),
            _completion("Found auth.", tokens=(10, 2)),
        ])
        service = self._service()
        self._configure(service)
        reply = service.chat(self._request())
        self.assertEqual(reply.stopped_reason, "answer")
        self.assertEqual(reply.answer, "Found auth.")
        self.assertEqual(len(reply.tool_calls), 1)
        self.assertEqual(reply.tool_calls[0].status, "ok")
        self.assertEqual(reply.tool_calls[0].arguments["query"], "auth")
        self.assertEqual(reply.usage.input_tokens, 20)
        self.assertEqual(reply.usage.output_tokens, 4)
        self.assertEqual(reply.scope, self.scope)
        self.assertEqual([call[0] for call in self.executor.calls], ["lookup_symbol"])
        definitions = self.transport.calls[0][2]["tools"]
        self.assertEqual(
            {item["function"]["name"] for item in definitions},
            {"lookup_symbol", "symbol_references", "trace_relationships", "read_source", "ask_knowledge"},
        )
        second = self.transport.calls[1][2]["messages"]
        tool_message = next(message for message in second if message["role"] == "tool")
        self.assertEqual(tool_message["tool_call_id"], "call-1")
        self.assertIn("1 match", tool_message["content"])

    def test_unknown_tool_is_denied_and_never_executed(self) -> None:
        self.transport.replies.extend([
            _completion("", (("call-1", "run_shell", "{}"),)),
            _completion("I cannot run shell commands."),
        ])
        service = self._service()
        self._configure(service)
        reply = service.chat(self._request())
        self.assertEqual(reply.tool_calls[0].status, "denied")
        self.assertEqual(reply.tool_calls[0].summary, "unknown_tool")
        self.assertEqual(self.executor.calls, [])
        self.assertEqual(reply.answer, "I cannot run shell commands.")

    def test_invalid_arguments_are_denied(self) -> None:
        self.transport.replies.extend([
            _completion("", (("call-1", "lookup_symbol", '{"query":"auth","extra":true}'),)),
            _completion("Denied."),
        ])
        service = self._service()
        self._configure(service)
        reply = service.chat(self._request())
        self.assertEqual(reply.tool_calls[0].status, "denied")
        self.assertEqual(reply.tool_calls[0].summary, "invalid_arguments")
        self.assertEqual(self.executor.calls, [])

    def test_tool_limit_and_scope_denial(self) -> None:
        self.transport.replies.append(_completion("", (("call-1", "lookup_symbol", '{"query":"auth"}'),)))
        service = self._service()
        self._configure(service)
        reply = service.chat(self._request(max_rounds=1))
        self.assertEqual(reply.stopped_reason, "tool_limit")
        self.assertEqual(reply.tool_calls[0].status, "ok")

        self.transport.replies.append(_completion("", (("call-2", "lookup_symbol", '{"query":"auth"}'),)))
        denied_executor = RecordingExecutor(error=ToolScopeDenied("outside snapshot"))
        service = self._service(executor=denied_executor)
        self._configure(service)
        reply = service.chat(self._request())
        self.assertEqual(reply.stopped_reason, "scope_denied")
        self.assertEqual(reply.tool_calls[0].status, "denied")
        self.assertEqual(reply.tool_calls[0].summary, "scope_denied")

    def test_provider_failure_is_masked(self) -> None:
        self.transport.replies.append(ProviderUnavailable(f"provider_rejected:{_KEY}"))
        service = self._service()
        self._configure(service)
        reply = service.chat(self._request())
        self.assertEqual(reply.stopped_reason, "unavailable")
        self.assertEqual(reply.tool_calls, ())
        self.assertNotIn(_KEY, reply.answer)
        self.transport.replies.append(ProviderUnavailable(f"provider_down:{_KEY}"))
        probe = service.probe()
        self.assertFalse(probe.ok)
        self.assertNotIn(_KEY, probe.detail)

    def test_scope_mismatch_is_a_409_and_default_validator_wires_graph_service(self) -> None:
        def reject(_request: ChatRequest) -> Snapshot:
            raise ProjectError("snapshot_changed", "The requested branch snapshot changed", status=409)

        service = self._service(validator=reject)
        self._configure(service)
        with self.assertRaises(ProjectError) as failure:
            service.chat(self._request())
        self.assertEqual(failure.exception.status, 409)

        class FakeProjects:
            def projects(self) -> tuple[Project, ...]:
                return (self.project,)

            project: Project

        graphs = type("FakeGraphs", (), {})()
        seen: list[object] = []

        def _scope(_repos: object, requested: object) -> tuple[Project, Snapshot]:
            seen.append(requested)
            return self.project, self.scope

        graphs._scope = _scope
        projects = FakeProjects()
        projects.project = self.project
        wired = HostedModelService(
            self.database, transport=self.transport,
            project_service=projects, graph_service=graphs, tool_executor=self.executor,
        )
        reply = wired.chat(self._request())
        self.assertEqual(reply.stopped_reason, "unavailable")
        self.assertEqual(reply.scope, self.scope)
        self.assertEqual(len(seen), 1)

    def test_router_uses_existing_authentication_pattern(self) -> None:
        self.assertEqual(
            {route.path for route in router.routes},
            {
                "/api/v1/settings/models", "/api/v1/settings/models/test", "/api/v1/chat",
            },
        )
        with patch.dict(os.environ, {"GRAPHSYNC_API_TOKEN": "local-token"}):
            with self.assertRaises(ProjectError) as failure:
                authenticate(None)
            self.assertEqual(failure.exception.status, 401)
            credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="local-token")
            self.assertIsNone(authenticate(credentials))
        service = self._service()
        self.assertFalse(get_models(service).configured)
        self.assertFalse(test_models(service).ok)
        self.assertTrue(save_models(ModelSettingsInput(
            provider="openai-compatible", base_url="http://127.0.0.1:11434",
            model="gpt-test", api_key=_KEY,
        ), service).configured)
        self.assertFalse(delete_models(service).configured)
        self.assertEqual(chat_route(self._request(), service).stopped_reason, "unavailable")


if __name__ == "__main__":
    unittest.main()
