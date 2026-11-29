"""Exercise the real SDK stdio transport against a loopback GraphSync API."""

import asyncio
from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import IsolatedAsyncioTestCase, skipIf
from unittest.mock import patch
from uuid import uuid4

from app.db import Database
from app.integrations.graph_mcp import RESOURCE_URI
from app.knowledge.graph import GraphService
from app.knowledge.graph_types import IndexGraphRequest
from app.projects.models import ProjectRegistration
from app.projects.service import ProjectService
from test_indexer import git

try:
    from mcp import Client, StdioServerParameters, stdio_client
except ImportError:
    Client = None

TOKEN = "local-test-mcp-token"
MAIN = "refs/heads/main"
FEATURE = "refs/heads/feature"
SOURCE = (
    "def normalize():\n"
    "    return 42\n\n"
    "def load_user():\n"
    "    return normalize()\n\n"
    "def login():\n"
    "    return load_user() + external_helper()\n"
)
TOOL_NAMES = {
    "lookup_symbol", "symbol_references", "trace_relationships", "ask_knowledge", "read_source",
    "read_shadow_graph", "preview_edit",
}
PROMPT_NAMES = {"explain_scope", "assess_impact", "review_edit_preview"}


@skipIf(Client is None, "Install the optional MCP extra to run the stdio tests")
class GraphMCPTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import uvicorn
        from app.main import app

        folder = Path(self.enterContext(TemporaryDirectory()))
        self.repo = folder / "repo"
        self.repo.mkdir()
        self.source = self.repo / "access.py"
        git(self.repo, "init", "-b", "main")
        self.source.write_bytes(SOURCE.encode("utf-8"))
        git(self.repo, "add", "--all")
        git(self.repo, "commit", "-m", "Authenticate on main")
        git(self.repo, "checkout", "-b", "feature")
        (self.repo / "feature.py").write_bytes(b"def branch_only(): return 7\n")
        git(self.repo, "add", "--all")
        git(self.repo, "commit", "-m", "Add branch-only symbol")
        git(self.repo, "checkout", "main")

        database = Database(folder / "factory.sqlite3")
        database.migrate()
        projects = ProjectService(database)
        self.project = projects.register(ProjectRegistration(
            repo_root=str(self.repo), integration_ref=MAIN, goal="Verify GraphSync MCP evidence",
        )).project
        snapshots = {item.ref: item for item in projects.branches(self.project.id).snapshots}
        service = GraphService(database, projects)
        self.views = {
            ref: service.index(self.project.id, IndexGraphRequest(
                snapshot_id=snapshot.id, ref=ref, commit_sha=snapshot.commit_sha,
            ))
            for ref, snapshot in snapshots.items()
        }
        self.main = self.views[MAIN].scope
        self.source.write_bytes(b"def dirty_worktree_only(): return 0\n")
        self.unchanged_status = git(self.repo, "status", "--porcelain")

        self.enterContext(patch.dict(os.environ, {"GRAPHSYNC_API_TOKEN": TOKEN, "GRAPHSYNC_DB_PATH": str(database.path)}))
        listening = self.enterContext(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
        listening.bind(("127.0.0.1", 0))
        self.port = listening.getsockname()[1]
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port,
                                                  log_config=None, access_log=False))
        thread = Thread(target=self.server.run, kwargs={"sockets": [listening]}, daemon=True)
        self.addCleanup(self._stop, thread)
        thread.start()
        async with asyncio.timeout(8):
            while not self.server.started:
                if not thread.is_alive():
                    self.fail("The loopback GraphSync fixture did not start")
                await asyncio.sleep(0.03)
        self.errlog = self.enterContext((folder / "mcp-stderr.log").open("w", encoding="utf-8"))

    def _stop(self, thread: Thread):
        self.server.should_exit = True
        thread.join(timeout=6)
        self.assertFalse(thread.is_alive(), "The loopback GraphSync fixture did not stop")

    def client(self, **changes):
        settings = {
            "GRAPHSYNC_API_TOKEN": TOKEN, "GRAPHSYNC_API_PORT": str(self.port),
            "GRAPHSYNC_MCP_PROJECT": str(self.project.id), "GRAPHSYNC_MCP_SNAPSHOT": str(self.main.id),
            "GRAPHSYNC_MCP_REF": self.main.ref, "GRAPHSYNC_MCP_COMMIT": self.main.commit_sha,
        }
        transport = stdio_client(StdioServerParameters(
            command=sys.executable, args=["-B", "-m", "app.integrations.graph_mcp"],
            env={**settings, **changes}, cwd=Path(__file__).resolve().parents[1],
        ), errlog=self.errlog)
        return Client(transport, read_timeout_seconds=10)

    def operator_overlay(self, ref, node_name, replacement, *, previous=None):
        graph = self.views[ref]
        node = next(item for item in graph.nodes if item.name == node_name)
        scope = graph.scope
        route = f"/api/v1/projects/{self.project.id}/knowledge/graph/overlays"
        content = {
            "snapshot_id": str(scope.id), "ref": ref, "commit_sha": scope.commit_sha,
            "evidence_id": str(node.evidence.id), "expected_content_hash": node.evidence.content_hash,
            "replacement": replacement,
        }
        if previous is not None:
            route += f"/{previous['session_id']}"
            content["expected_generation"] = previous["generation"]
        with closing(HTTPConnection("127.0.0.1", self.port, timeout=5)) as connection:
            connection.request("POST", route, body=json.dumps(content), headers={
                "Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json",
            })
            with connection.getresponse() as response:
                payload = response.read()
                self.assertEqual(response.status, 201 if previous is None else 200, payload)
        return json.loads(payload)

    async def test_real_stdio_tools_resources_prompt_and_preview_on_bound_revision(self):
        async with self.client() as client:
            self.assertEqual(client.server_info.name, "GraphSync")
            self.assertTrue(client.protocol_version)
            tools = (await client.list_tools()).tools
            self.assertEqual({tool.name for tool in tools}, TOOL_NAMES)
            self.assertTrue(all(tool.annotations.read_only_hint and not tool.annotations.destructive_hint
                                for tool in tools if tool.name != "ask_knowledge"))
            ask_tool = next(tool for tool in tools if tool.name == "ask_knowledge")
            self.assertFalse(ask_tool.annotations.read_only_hint)
            self.assertFalse(ask_tool.annotations.destructive_hint)
            self.assertEqual([str(item.uri) for item in (await client.list_resources()).resources], [RESOURCE_URI])
            self.assertEqual({item.name for item in (await client.list_prompts()).prompts}, PROMPT_NAMES)

            lookup = await client.call_tool("lookup_symbol", {"query": "login"})
            self.assertFalse(lookup.is_error, lookup.content)
            self.assertEqual(lookup.structured_content["scope"]["commit_sha"], self.main.commit_sha)
            selected, = lookup.structured_content["matches"]
            self.assertEqual(selected["name"], "login")
            self.assertEqual(selected["evidence"]["span"]["start_line"], 7)
            references = await client.call_tool("symbol_references", {"node_id": selected["id"], "direction": "outgoing"})
            self.assertFalse(references.is_error, references.content)
            self.assertEqual(references.structured_content["unresolved_edges"], 1)
            trace = (await client.call_tool("trace_relationships", {
                "node_id": selected["id"], "direction": "outgoing", "depth": 2,
            })).structured_content
            self.assertEqual([(item["node"]["name"], item["depth"]) for item in trace["paths"]],
                             [("load_user", 1), ("normalize", 2)])
            self.assertEqual(trace["unresolved_edges"], 1)
            self.assertEqual(trace["paths"][1]["steps"][0]["evidence"]["span"]["start_line"], 8)
            incoming = (await client.call_tool("trace_relationships", {
                "node_id": trace["paths"][1]["node"]["id"], "direction": "incoming", "depth": 2,
            })).structured_content
            self.assertEqual([(item["node"]["name"], item["depth"]) for item in incoming["paths"]],
                             [("load_user", 1), ("login", 2)])

            source = await client.call_tool("read_source", {"evidence_id": selected["evidence"]["id"]})
            self.assertFalse(source.is_error, source.content)
            self.assertIn("def login():", source.structured_content["text"])
            self.assertNotIn("dirty_worktree_only", source.structured_content["text"])
            preview = await client.call_tool("preview_edit", {
                "evidence_id": selected["evidence"]["id"],
                "expected_content_hash": selected["evidence"]["content_hash"],
                "replacement": "def login():\n    return load_user()",
            })
            self.assertFalse(preview.is_error, preview.content)
            self.assertTrue(preview.structured_content["syntax"]["valid"])
            self.assertIn("+    return load_user()", preview.structured_content["patch"])

            resource = await client.read_resource(RESOURCE_URI)
            facts = json.loads(resource.contents[0].text)
            self.assertEqual(facts["scope"]["snapshot_id"], str(self.main.id))
            self.assertEqual(facts["node_counts"]["definition"], 3)
            prompt = await client.get_prompt("explain_scope")
            self.assertIn("line ranges", prompt.messages[0].content.text)
            self.assertIn("incoming callers", (await client.get_prompt("assess_impact")).messages[0].content.text)
            self.assertIn("buffer hash", (await client.get_prompt("review_edit_preview")).messages[0].content.text)

        self.assertEqual(git(self.repo, "status", "--porcelain"), self.unchanged_status)
        self.assertEqual(self.source.read_bytes(), b"def dirty_worktree_only(): return 0\n")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.main.commit_sha)

    async def test_invocation_rejects_other_scope_unknown_tools_and_invalid_credential(self):
        async with self.client() as client:
            other = next(node for node in self.views[FEATURE].nodes if node.name == "branch_only")
            missing = await client.call_tool("lookup_symbol", {"query": "branch_only"})
            self.assertEqual(missing.structured_content["matches"], [])
            denied = await client.call_tool("read_source", {"evidence_id": str(other.evidence.id)})
            self.assertTrue(denied.is_error)
            self.assertNotIn("branch_only", repr(denied.content))
            invalid_depth = await client.call_tool("trace_relationships", {"node_id": str(other.id), "depth": 4})
            self.assertTrue(invalid_depth.is_error)
            unknown = await client.call_tool("apply_edit", {})
            self.assertTrue(unknown.is_error)
        bad_token = "test-incorrect-token"
        async with self.client(GRAPHSYNC_API_TOKEN=bad_token) as client:
            denied = await client.call_tool("lookup_symbol", {"query": "login"})
            self.assertTrue(denied.is_error)
            self.assertNotIn(bad_token, repr(denied.content))
            self.assertFalse(denied.structured_content)

    async def test_shadow_graph_reads_latest_operator_generation_and_denies_other_scope(self):
        first = self.operator_overlay(MAIN, "login", "def login_shadow():\n    return normalize()")
        other = self.operator_overlay(FEATURE, "branch_only", "def feature_shadow(): return 8")
        async with self.client() as client:
            result = await client.call_tool("read_shadow_graph", {"session_id": first["session_id"]})
            self.assertFalse(result.is_error, result.content)
            shadow = result.structured_content
            self.assertEqual(shadow["generation"], 1)
            self.assertEqual(shadow["buffer_hash"], first["buffer_hash"])
            self.assertEqual(shadow["scope"]["commit_sha"], self.main.commit_sha)
            self.assertEqual(shadow["path"], "access.py")
            self.assertTrue(shadow["syntax"]["valid"])
            self.assertIn("login_shadow", {item["name"] for item in shadow["records"]})

            second = self.operator_overlay(MAIN, "login", "def login_debug():\n    return 7", previous=first)
            latest = (await client.call_tool("read_shadow_graph", {
                "session_id": first["session_id"],
            })).structured_content
            self.assertEqual(latest["generation"], 2)
            self.assertEqual(latest["buffer_hash"], second["buffer_hash"])
            self.assertNotEqual(latest["buffer_hash"], shadow["buffer_hash"])
            self.assertNotIn("login_shadow", {item["name"] for item in latest["records"]})
            self.assertIn("login_debug", {item["name"] for item in latest["records"]})
            committed = (await client.call_tool("lookup_symbol", {"query": "login"})).structured_content
            self.assertEqual({item["name"] for item in committed["matches"]}, {"login"})

            for session_id in (other["session_id"], str(uuid4())):
                denied = await client.call_tool("read_shadow_graph", {"session_id": session_id})
                self.assertTrue(denied.is_error)
                self.assertFalse(denied.structured_content)
                self.assertNotIn("feature_shadow", repr(denied.content))

        self.assertEqual(self.source.read_bytes(), b"def dirty_worktree_only(): return 0\n")
        self.assertEqual(git(self.repo, "status", "--porcelain"), self.unchanged_status)
