"""Scoped replay and SSE route tests using a real SQLite outbox."""

import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4, uuid5

from app.contracts.domain import Project, Snapshot, Task
from app.db import Database
from app.main import app, contract_openapi
from app.projects.service import ProjectError, ProjectService
from app.telemetry.replay import Cursor, ReplayService, StreamScope

MAIN = "refs/heads/main"
FEATURE = "refs/heads/feature"
HEAD = "a" * 40
TOKEN = "test-events-token"


class ReplayFixture:
    def __init__(self, root: str) -> None:
        self.database = Database(Path(root) / "factory.sqlite3")
        self.database.migrate()
        self.service = ProjectService(self.database)
        self.replay = ReplayService(self.database, self.service, page_size=2, replay_limit=5)
        self.project_id = self.create_project(root)
        self.other_id = self.create_project(root)
        self.heads = {MAIN: HEAD, FEATURE: HEAD}
        self.main = self.add_snapshot(MAIN, HEAD)
        self.feature = self.add_snapshot(FEATURE, HEAD)
        self.previous = self.add_snapshot(MAIN, "b" * 40)
        self.scope = StreamScope(
            project_id=self.project_id, snapshot_id=self.main.id, ref=MAIN, commit_sha=HEAD,
        )

    def ref_head(self, ref: str) -> str:
        if ref not in self.heads:
            raise ValueError("Missing ref")
        return self.heads[ref]

    def create_project(self, root: str):
        project = uuid4()
        with self.database.transaction(project) as repos:
            repos.projects.add(Project(
                id=project, goal="Test scoped replay", repo_root=root, integration_ref=MAIN, policy_version=1,
            ))
        return project

    def add_snapshot(self, ref: str, commit: str) -> Snapshot:
        snapshot = Snapshot(
            id=uuid5(self.project_id, f"{ref}\0{commit}"), project_id=self.project_id, ref=ref, commit_sha=commit,
        )
        with self.database.transaction(self.project_id) as repos:
            repos.snapshots.add(snapshot)
        return snapshot

    def add_task(self, ref: str) -> Task:
        task = Task(
            id=uuid4(), project_id=self.project_id, title=ref,
            acceptance=("Checked",), target_ref=ref,
        )
        with self.database.transaction(self.project_id) as repos:
            repos.tasks.add(task)
        return task

    def add_event(self, marker: str, ref: str | None = None, snapshot: Snapshot | None = None, *, project=None):
        with self.database.transaction(project or self.project_id) as repos:
            return repos.events.append(
                "task.changed", {"value": marker}, ref=ref, snapshot_id=snapshot.id if snapshot else None,
            )


class ReplayServiceTest(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(TemporaryDirectory())
        self.fixture = ReplayFixture(temporary)
        self.replay = self.fixture.replay
        self.scope = self.fixture.scope
        self.enterContext(patch.object(self.fixture.service, "_checkout", return_value=self.fixture))

    def cursor(self, sequence: int) -> Cursor:
        return Cursor(self.scope.project_id, self.scope.snapshot_id, sequence)

    def test_snapshot_contains_branch_tasks_and_current_project_watermark(self):
        main_task = self.fixture.add_task(MAIN)
        self.fixture.add_task(FEATURE)
        self.fixture.add_event("other project", MAIN, project=self.fixture.other_id)
        self.fixture.add_event("other branch", FEATURE)
        event = self.fixture.add_event("current branch", MAIN)

        batch = self.replay.open(self.scope)
        snapshot, = batch.frames
        self.assertEqual(snapshot.kind, "snapshot")
        self.assertEqual(snapshot.data.scope, self.fixture.main)
        self.assertEqual(snapshot.data.tasks, (main_task,))
        self.assertEqual(batch.cursor, self.cursor(event.seq))
        self.assertEqual(snapshot.cursor, batch.cursor)

    def test_hidden_events_advance_cursor_without_data_or_false_gap(self):
        current = self.fixture.add_event("visible", MAIN)
        self.fixture.add_event("hidden branch payload", FEATURE, self.fixture.feature)
        self.fixture.add_event("hidden old snapshot payload", MAIN, self.fixture.previous)
        self.fixture.add_event("unscoped payload")
        last = self.fixture.add_event("visible exact snapshot", MAIN, self.fixture.main)
        self.fixture.add_event("hidden project payload", MAIN, project=self.fixture.other_id)

        batch = self.replay.open(self.scope, self.cursor(0).encode())
        self.assertEqual([frame.kind for frame in batch.frames], ["change", "cursor"])
        self.assertEqual(batch.frames[0].data, current)
        self.assertIsNone(batch.frames[1].data)
        self.assertEqual(batch.cursor, self.cursor(2))
        self.assertFalse(batch.caught_up)
        batch = self.replay.poll(self.scope, batch.cursor)
        self.assertEqual([frame.kind for frame in batch.frames], ["cursor"])
        self.assertEqual(batch.cursor, self.cursor(4))
        batch = self.replay.poll(self.scope, batch.cursor)
        self.assertEqual([frame.data for frame in batch.frames], [last])
        self.assertEqual(batch.cursor, self.cursor(last.seq))
        self.assertTrue(batch.caught_up)

        self.assertEqual(self.replay.poll(self.scope, batch.cursor).frames, ())
        reconnected = self.replay.open(self.scope, batch.cursor.encode())
        self.assertEqual([frame.kind for frame in reconnected.frames], ["cursor"])

    def test_scope_changes_invalid_cursor_and_unknown_project_fail_closed(self):
        other = Cursor(self.scope.project_id, self.fixture.feature.id, 0)
        foreign = Cursor(self.fixture.other_id, self.scope.snapshot_id, 0)
        for cursor in (other, foreign):
            batch = self.replay.open(self.scope, cursor.encode())
            self.assertEqual(batch.frames[0].data.reason, "cursor_scope_mismatch")
            self.assertIsNone(batch.cursor)
        for cursor in ("1", self.cursor(0).encode() + "\n", self.cursor(2**63).encode()):
            self.assertEqual(self.replay.open(self.scope, cursor).frames[0].data.reason, "cursor_invalid")
        with self.assertRaisesRegex(ProjectError, "Project does not exist"):
            self.replay.open(self.scope.model_copy(update={"project_id": uuid4()}))

        self.fixture.heads[MAIN] = "c" * 40
        self.assertEqual(self.replay.poll(self.scope, self.cursor(0)).frames[0].data.reason, "snapshot_changed")
        self.assertEqual(self.replay.open(self.scope).frames[0].data.reason, "snapshot_changed")

    def test_physical_gap_and_future_cursor_reset_without_partial_replay(self):
        self.fixture.add_event("available", MAIN)
        gap = self.fixture.add_event("removed", FEATURE)
        self.fixture.add_event("available after gap", MAIN)
        with closing(sqlite3.connect(self.fixture.database.path)) as connection, connection:
            connection.execute(
                "DELETE FROM events WHERE project_id=? AND seq=?", (str(self.scope.project_id), gap.seq),
            )
        for cursor in (self.cursor(0), self.cursor(gap.seq), self.cursor(10)):
            batch = self.replay.open(self.scope, cursor.encode())
            frame, = batch.frames
            self.assertEqual((frame.kind, frame.data.reason), ("reset", "history_gap"))
            self.assertIsNone(frame.cursor)

    def test_replay_limit_counts_hidden_rows_and_fresh_snapshot_recovers(self):
        for index in range(6):
            self.fixture.add_event(str(index), FEATURE)
        batch = self.replay.open(self.scope, self.cursor(0).encode())
        self.assertEqual(batch.frames[0].data.reason, "replay_limit")
        current = self.replay.open(self.scope)
        self.assertEqual(current.cursor, self.cursor(6))
        self.assertEqual(current.frames[0].kind, "snapshot")


class EventRouteTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fixture = ReplayFixture(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(self.fixture.service, "_checkout", return_value=self.fixture))
        self.enterContext(patch.object(app.state, "event_replay", self.fixture.replay, create=True))
        self.enterContext(patch.dict(os.environ, {"GRAPHSYNC_API_TOKEN": TOKEN}))

    async def fetch(self, *, token=None, cursor=None, disconnect=False):
        scope = self.fixture.scope
        headers = []
        if token:
            headers.append((b"authorization", f"Bearer {token}".encode()))
        if cursor:
            headers.append((b"last-event-id", cursor.encode()))
        disconnected = asyncio.Event()
        delivered_request = False
        sent = []

        async def receive():
            nonlocal delivered_request
            if not delivered_request:
                delivered_request = True
                return {"type": "http.request", "body": b""}
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)
            if disconnect and message.get("body"):
                disconnected.set()

        await asyncio.wait_for(app({
            "type": "http", "method": "GET", "headers": headers, "scheme": "http",
            "path": f"/api/v1/projects/{scope.project_id}/events",
            "query_string": urlencode({
                "snapshot": scope.snapshot_id, "ref": scope.ref, "commit": scope.commit_sha,
            }).encode(),
            "http_version": "1.1", "client": ("127.0.0.1", 4567), "server": ("127.0.0.1", 8000),
        }, receive, send), timeout=3)
        body = b"".join(message.get("body", b"") for message in sent[1:])
        return sent[0]["status"], dict(sent[0]["headers"]), body

    async def test_route_requires_auth_and_disconnects_after_snapshot(self):
        status, _, body = await self.fetch()
        self.assertEqual((status, json.loads(body)["code"]), (401, "authentication_required"))
        status, headers, body = await self.fetch(token=TOKEN, disconnect=True)
        self.assertEqual(status, 200)
        self.assertEqual(headers[b"content-type"], b"text/event-stream; charset=utf-8")
        self.assertIn(b"no-store", headers[b"cache-control"])
        self.assertIn(b"event: snapshot", body)
        self.assertIn(b"id: ", body)
        response = contract_openapi()["paths"]["/api/v1/projects/{project_id}/events"]["get"]
        self.assertIn("text/event-stream", response["responses"]["200"]["content"])

    async def test_route_accepts_last_event_id_and_terminates_reset(self):
        scope = self.fixture.scope
        cursor = Cursor(scope.project_id, scope.snapshot_id, 0).encode()
        self.fixture.add_event("changed", MAIN)
        status, _, body = await self.fetch(token=TOKEN, cursor=cursor, disconnect=True)
        self.assertEqual(status, 200)
        self.assertIn(b"event: change", body)
        self.assertIn(b'"value":"changed"', body)
        status, _, body = await self.fetch(token=TOKEN, cursor="invalid")
        self.assertEqual(status, 200)
        self.assertEqual(body, b'event: reset\ndata: {"reason":"cursor_invalid"}\n\n')
