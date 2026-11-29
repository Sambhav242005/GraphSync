"""Offline graph-search tests against committed snapshots and fake embeddings."""

import asyncio
import json
import os
from pathlib import Path
import sqlite3
from subprocess import run
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.db import Database
from app.knowledge.graph import GraphService
from app.knowledge.graph_types import IndexGraphRequest
from app.knowledge.search import (
    DIMENSIONS, MODEL, EmbeddingBatch, GraphSearchRequest, GraphSearchService, HostedSearch, _gemini,
)
from app.main import app, contract_openapi
from app.projects.models import ProjectRegistration
from app.projects.service import ProjectError, ProjectService

TOKEN = "graph-search-test-token"
MAIN = "refs/heads/main"


def vector(index: int) -> tuple[float, ...]:
    return tuple(1.0 if position == index else 0.0 for position in range(DIMENSIONS))


class GraphSearchTest(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.repo = folder / "repo"
        self.repo.mkdir()
        self.git("init", "-b", "main")
        (self.repo / "authentication.py").write_text(
            "def loginSession():\n    return 'not model input'\n\ndef authorizeUser():\n    return True\n",
            encoding="utf-8",
        )
        self.commit()
        self.git("checkout", "-b", "feature")
        (self.repo / "feature.py").write_text("def ephemeralonly():\n    return None\n", encoding="utf-8")
        self.commit()
        self.git("checkout", "main")
        database = Database(folder / "state.sqlite3")
        database.migrate()
        projects = ProjectService(database)
        self.graph = GraphService(database, projects)
        self.project = projects.register(ProjectRegistration(
            repo_root=str(self.repo), integration_ref=MAIN, goal="Test scoped search",
        )).project
        self.main, self.feature = projects.branches(self.project.id).snapshots
        for snapshot in (self.main, self.feature):
            self.graph.index(self.project.id, IndexGraphRequest(
                snapshot_id=snapshot.id, ref=snapshot.ref, commit_sha=snapshot.commit_sha,
            ))

    def git(self, *args):
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        process = run(
            ["git", "-c", "user.name=GraphSync Test", "-c", "user.email=tests@example.invalid",
             "-C", str(self.repo), *args], text=True, env=env, capture_output=True, check=False, timeout=15,
        )
        self.assertEqual(process.returncode, 0, process.stderr)

    def commit(self):
        self.git("add", "--all")
        self.git("commit", "-m", "Search fixture")

    def request(self, query, *, snapshot=None, **kwargs):
        snapshot = snapshot or self.main
        return GraphSearchRequest(
            snapshot_id=snapshot.id, ref=snapshot.ref, commit_sha=snapshot.commit_sha, query=query, **kwargs,
        )

    def test_default_concept_search_returns_exact_evidence_and_isolation(self):
        with patch.object(GraphSearchService, "_hosted", side_effect=AssertionError("Unexpected hosted request")):
            service = GraphSearchService(self.graph)
            found = service.search(self.project.id, self.request("Where does sign in happen?"))
            feature = service.search(self.project.id, self.request("ephemeralonly", snapshot=self.feature))
            main = service.search(self.project.id, self.request("ephemeralonly"))
        self.assertEqual((found.mode, found.local_method, found.hosted.state), ("local", "fts5", "not_requested"))
        self.assertIn("loginSession", [hit.node.name for hit in found.hits])
        login = next(hit for hit in found.hits if hit.node.name == "loginSession")
        self.assertIn("login", login.matched_terms)
        self.assertEqual(login.node.evidence.span.path, "authentication.py")
        self.assertEqual(login.node.evidence.span.start_line, 1)
        self.assertEqual(login.node.evidence.snapshot_id, self.main.id)
        self.assertEqual(main.hits, ())
        self.assertEqual([hit.node.name for hit in feature.hits], ["ephemeralonly"])
        self.assertEqual(feature.hits[0].node.evidence.snapshot_id, self.feature.id)

    def test_local_fts_errors_fall_back_and_stale_scope_is_rejected(self):
        service = GraphSearchService(self.graph)
        with patch("app.knowledge.search._fts_scores", side_effect=sqlite3.OperationalError):
            result = service.search(self.project.id, self.request("login"))
        self.assertEqual(result.local_method, "term_overlap")
        self.assertIn("loginSession", [hit.node.name for hit in result.hits])
        request = self.request("login").model_copy(update={"snapshot_id": self.feature.id})
        with self.assertRaisesRegex(ProjectError, "snapshot changed"):
            service.search(self.project.id, request)

    def test_hosted_ranker_runs_one_redacted_bounded_metadata_batch(self):
        raw_secret = "ghp_" + "s" * 30
        captured = []

        def provider(items):
            captured.append(items)
            vectors = tuple(vector(0 if "title: authorize user" in item else 1) for item in items[1:])
            return EmbeddingBatch(HostedSearch(state="used", model=MODEL, request_count=1), (vector(0), *vectors))

        service = GraphSearchService(self.graph, embed=provider)
        result = service.search(self.project.id, self.request("authentication password=" + raw_secret, hosted=True))
        self.assertEqual((result.mode, result.hosted.model, result.hosted.request_count), ("hybrid", MODEL, 1))
        self.assertEqual(result.hits[0].node.name, "authorizeUser")
        self.assertEqual(len(captured), 1)
        self.assertLessEqual(len(captured[0]), 17)
        self.assertTrue(captured[0][0].startswith("task: code retrieval | query: "))
        self.assertNotIn(raw_secret, repr(captured))
        self.assertNotIn("not model input", repr(captured))
        self.assertNotIn(str(self.repo), repr(captured))
        self.assertTrue(all(hit.node.evidence.snapshot_id == self.main.id for hit in result.hits))

    def test_disabled_unconfigured_and_malformed_hosted_results_keep_local_hits(self):
        request = self.request("authentication", hosted=True)
        with patch.dict(os.environ, {"GRAPHSYNC_ENABLE_GEMINI_EMBEDDINGS": "0"}):
            disabled = GraphSearchService(self.graph).search(self.project.id, request)
        self.assertEqual((disabled.hosted.state, disabled.hosted.request_count), ("disabled", 0))
        with patch.dict(os.environ, {
            "GRAPHSYNC_ENABLE_GEMINI_EMBEDDINGS": "1", "GRAPHSYNC_GEMINI_EMBEDDING_API_KEY": "",
        }):
            unconfigured = GraphSearchService(self.graph).search(self.project.id, request)
        self.assertEqual((unconfigured.hosted.state, unconfigured.hosted.request_count), ("unconfigured", 0))

        for malformed in ((float("nan"),) * DIMENSIONS, (1.0,), (0.0,) * DIMENSIONS):
            def provider(items):
                return EmbeddingBatch(
                    HostedSearch(state="used", model=MODEL, request_count=1), (malformed,) * len(items),
                )

            result = GraphSearchService(self.graph, embed=provider).search(self.project.id, request)
            self.assertEqual((result.mode, result.hosted.state, result.hosted.request_count), ("local", "failed", 1))
            self.assertEqual(result.hits, disabled.hits)

    def test_authenticated_route_publishes_typed_search_and_sane_limit(self):
        path = "/api/v1/projects/{project_id}/knowledge/graph/search"
        schema = contract_openapi()
        self.assertIn(path, schema["paths"])
        self.assertIn("GraphSearchView", schema["components"]["schemas"])
        service = GraphSearchService(self.graph)
        with patch.dict(os.environ, {"GRAPHSYNC_API_TOKEN": TOKEN}), patch.object(
            app.state, "graph_search", service, create=True,
        ):
            self.assertEqual(asyncio.run(self.fetch(None))[0], 401)
            status, graph = asyncio.run(self.fetch(TOKEN))
        self.assertEqual(status, 200)
        self.assertEqual((len(graph["hits"]), graph["scope"]["id"]), (1, str(self.main.id)))

    async def fetch(self, token):
        headers = [(b"content-type", b"application/json")]
        if token:
            headers.append((b"authorization", f"Bearer {token}".encode()))
        sent = []

        async def receive():
            return {"type": "http.request", "body": self.request("login", limit=1).model_dump_json().encode()}

        async def send(message):
            sent.append(message)

        await app({
            "type": "http", "method": "POST", "path": f"/api/v1/projects/{self.project.id}/knowledge/graph/search",
            "headers": headers, "query_string": b"", "scheme": "http", "http_version": "1.1",
            "client": ("127.0.0.1", 4567), "server": ("127.0.0.1", 8000),
        }, receive, send)
        return sent[0]["status"], json.loads(sent[1]["body"])


class GeminiEmbeddingTransportTest(unittest.TestCase):
    def test_sdk_dispatches_one_offline_mock_batch_with_separate_inputs(self):
        try:
            from google import genai
            import httpx2
        except ImportError:
            self.skipTest("Optional Google Gemini SDK is unavailable")
        real_client = genai.Client
        captured = []

        def mock_transport(request):
            captured.append(request)
            return httpx2.Response(200, json={"embeddings": [{"values": vector(0)}, {"values": vector(1)}]})

        def make_client(**options):
            options["http_options"].client_args["transport"] = httpx2.MockTransport(mock_transport)
            return real_client(**options)

        with patch.dict(os.environ, {
            "GRAPHSYNC_ENABLE_GEMINI_EMBEDDINGS": "1", "GRAPHSYNC_GEMINI_EMBEDDING_API_KEY": "synthetic-key",
        }), patch.object(genai, "Client", side_effect=make_client):
            result = _gemini(("bounded query", "bounded metadata"))
        self.assertEqual((result.status.state, result.status.request_count, len(result.vectors)), ("used", 1, 2))
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0].url.host, "generativelanguage.googleapis.com")
        self.assertTrue(captured[0].url.path.endswith(f"/{MODEL}:batchEmbedContents"))
        body = json.loads(captured[0].content)
        self.assertEqual(len(body["requests"]), 2)
        self.assertEqual([item["content"]["parts"][0]["text"] for item in body["requests"]],
                         ["bounded query", "bounded metadata"])
