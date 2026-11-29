"""Offline acceptance for immutable originals and scoped extraction jobs."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from app.contracts.domain import GraphRecord, Project, Snapshot, Task
from app.db import Attempt, Database, Entity
from app.knowledge.intake import KnowledgeIntake
from app.knowledge.types import MAX_CONTENT_BYTES, KnowledgeSubmission

MAIN = "refs/heads/main"
FEATURE = "refs/heads/feature"


class KnowledgeIntakeTests(TestCase):
    def setUp(self) -> None:
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.path = directory / "factory.sqlite3"
        self.db = Database(self.path)
        self.db.migrate()
        self.project = self._project(directory / "repo")
        self.foreign = self._project(directory / "other")
        self.main = self._snapshot(self.project, MAIN)
        self.feature = self._snapshot(self.project, FEATURE)
        self.other = self._snapshot(self.foreign, MAIN)
        self.intake = KnowledgeIntake(self.db, self.project)

    def _project(self, path: Path):
        project = Project(id=uuid4(), repo_root=str(path), integration_ref=MAIN, goal="Fixture", policy_version=1)
        with self.db.transaction(project.id) as repos:
            repos.projects.add(project)
        return project.id

    def _snapshot(self, project_id, ref, state="ready"):
        snapshot = Snapshot(id=uuid4(), project_id=project_id, ref=ref, commit_sha="a" * 40, state=state)
        with self.db.transaction(project_id) as repos:
            repos.snapshots.add(snapshot)
        return snapshot

    def _input(self, *, snapshot=None, kind="note", content="observed", **kwargs):
        snapshot = snapshot or self.main
        return KnowledgeSubmission(snapshot_id=snapshot.id, ref=snapshot.ref, kind=kind, content=content, **kwargs)

    def test_concurrent_duplicate_retains_one_original_evidence_job_and_event(self):
        content = b"\xef\xbb\xbfPreserve these bytes.\r\n"
        submission = self._input(content=content)
        actor = uuid4()
        with ThreadPoolExecutor(max_workers=4) as workers:
            results = list(workers.map(lambda _: self.intake.ingest(submission, actor_id=actor), range(4)))
        self.assertEqual(sum(result.created for result in results), 1)
        self.assertEqual(len({result.original.id for result in results}), 1)
        self.assertEqual(len({result.evidence.id for result in results}), 1)
        self.assertEqual(len({result.extraction.id for result in results}), 1)
        result = results[0]
        reopened = Database(self.path)
        with reopened.read(self.project) as repos:
            original = repos.notes.get(self.main.id, result.original.id)
            self.assertEqual(original.content, content)
            self.assertEqual(original.actor_id, actor)
            self.assertEqual(original.text(), content.decode("utf-8"))
            self.assertEqual(repos.notes.for_original(self.main.id, original.id).state, "pending")
            evidence = repos.evidence.get(original.evidence_id)
            self.assertEqual((evidence.source_id, evidence.content_hash, evidence.snapshot_id),
                             (original.id, sha256(content).hexdigest(), self.main.id))
            event, = repos.events.after()
            self.assertEqual((event.kind, event.ref, event.snapshot_id, event.actor_id),
                             ("note.created", MAIN, self.main.id, actor))
            self.assertEqual(event.payload["evidence_id"], str(evidence.id))
            self.assertNotIn("Preserve", repr(event.payload))
            self.assertNotIn("Preserve", original.model_dump_json())

    def test_equal_originals_are_distinct_across_snapshots_actors_and_sources(self):
        baseline = self.intake.ingest(self._input())
        related = (
            self.intake.ingest(self._input(snapshot=self.feature)),
            self.intake.ingest(self._input(), actor_id=uuid4()),
            self.intake.ingest(self._input(source_key="independent-event")),
            KnowledgeIntake(self.db, self.foreign).ingest(self._input(snapshot=self.other)),
        )
        self.assertEqual(len({result.original.id for result in (baseline, *related)}), 5)
        self.assertTrue(all(result.original.content_hash == baseline.original.content_hash for result in related))
        with self.db.read(self.project) as repos:
            self.assertIsNone(repos.notes.get(self.feature.id, baseline.original.id))
            self.assertIsNone(repos.notes.get(self.other.id, related[-1].original.id))
            self.assertIsNone(repos.notes.for_original(self.feature.id, baseline.original.id))
            self.assertIsNone(repos.evidence.get(related[-1].evidence.id))
        with self.db.read(self.foreign) as repos:
            self.assertIsNone(repos.notes.get(self.main.id, baseline.original.id))
            self.assertEqual(len(repos.events.after()), 1)

    def test_decisions_are_proposals_and_logs_preserve_binary_originals(self):
        decision = self.intake.ingest(self._input(kind="decision", content="Approved by me."))
        log = self.intake.ingest(self._input(kind="log", content=b"\x00\xffcrash\r\n"))
        self.assertEqual((decision.original.status, decision.evidence.kind), ("proposed", "decision"))
        self.assertEqual((log.original.status, log.evidence.kind), ("observed", "log"))
        self.assertEqual(log.original.content_format, "bytes")
        self.assertIsNone(log.original.text())
        with self.db.read(self.project) as repos:
            stored = repos.notes.get(self.main.id, log.original.id)
            self.assertEqual(stored.content, b"\x00\xffcrash\r\n")
            self.assertEqual(repos.graph.list(), [])
            self.assertNotIn("crash", repr(repos.events.after()))

    def test_proposed_decision_cannot_authorize_project_wide_intent(self):
        result = self.intake.ingest(self._input(kind="decision"))
        entity = Entity(id=uuid4(), project_id=self.project, kind="feature", canonical_key="account")
        record = GraphRecord(
            id=uuid4(), project_id=self.project, approved_decision_id=result.original.id,
            layer="intentional", subject_id=entity.id, predicate="requirement",
            value="User approval", evidence_ids=(result.evidence.id,), status="verified", revision=1,
        )
        with self.db.transaction(self.project) as repos:
            repos.entities.add(entity)
            with self.assertRaisesRegex(sqlite3.IntegrityError, "cannot authorize"):
                repos.graph.add(record)
            self.assertIsNone(repos.graph.get(record.id))

    def test_snapshot_and_task_scope_are_exact(self):
        unavailable = self._snapshot(self.project, MAIN, "unavailable")
        wrong_branch = self._input().model_copy(update={"ref": FEATURE})
        for submission in (wrong_branch, self._input(snapshot=self.other), self._input(snapshot=unavailable)):
            with self.assertRaisesRegex(ValueError, "project and branch"):
                self.intake.ingest(submission)

        task = Task(id=uuid4(), project_id=self.project, target_ref=MAIN, title="Task", acceptance=("Test",))
        attempt = Attempt(
            id=uuid4(), project_id=self.project, task_id=task.id, snapshot_id=self.feature.id,
            created_at=datetime.now(timezone.utc),
        )
        with self.db.transaction(self.project) as repos:
            repos.tasks.add(task)
            repos.attempts.add(attempt)
        with self.assertRaisesRegex(ValueError, "task is outside"):
            self.intake.ingest(self._input(snapshot=self.feature, task_id=task.id))
        with self.assertRaisesRegex(ValueError, "attempt is outside"):
            self.intake.ingest(self._input(snapshot=self.main, attempt_id=attempt.id))
        with self.assertRaisesRegex(ValueError, "attempt is outside"):
            self.intake.ingest(self._input(snapshot=self.feature, attempt_id=attempt.id, task_id=uuid4()))
        result = self.intake.ingest(self._input(snapshot=self.feature, attempt_id=attempt.id))
        self.assertEqual((result.original.attempt_id, result.original.task_id), (attempt.id, task.id))
        with self.db.read(self.project) as repos:
            self.assertEqual(len(repos.events.after()), 1)

    def test_content_byte_limits_and_encoding_validation_leave_no_side_effects(self):
        for content in ("", b"", b"x" * (MAX_CONTENT_BYTES + 1), "é" * (MAX_CONTENT_BYTES // 2 + 1)):
            with self.assertRaisesRegex(ValueError, "bytes"):
                self.intake.ingest(self._input(kind="log", content=content))
        with self.assertRaisesRegex(ValueError, "valid UTF-8"):
            self.intake.ingest(self._input(content=b"\xff"))
        with self.db.read(self.project) as repos:
            self.assertEqual(repos.events.after(), [])
        original = self.intake.ingest(self._input(content="é" * (MAX_CONTENT_BYTES // 2))).original
        self.assertEqual(len(original.content), MAX_CONTENT_BYTES)

    def test_event_failure_rolls_back_original_evidence_and_queue(self):
        note_id, evidence_id = uuid4(), uuid4()
        with (
            patch("app.knowledge.intake.uuid4", side_effect=(note_id, evidence_id)),
            patch("app.db.repositories.Events.append", side_effect=RuntimeError("outbox write failed")),
        ):
            with self.assertRaisesRegex(RuntimeError, "outbox write failed"):
                self.intake.ingest(self._input())
        with self.db.read(self.project) as repos:
            self.assertIsNone(repos.notes.get(self.main.id, note_id))
            self.assertIsNone(repos.evidence.get(evidence_id))
            self.assertIsNone(repos.notes.for_original(self.main.id, note_id))
            self.assertEqual(repos.events.after(), [])
        self.assertTrue(self.intake.ingest(self._input()).created)

    def test_originals_are_immutable_at_the_sqlite_boundary(self):
        record = self.intake.ingest(self._input()).original
        key = (str(self.project), str(record.id))
        with closing(sqlite3.connect(self.path)) as connection:
            for statement in (
                "UPDATE knowledge_notes SET content = X'00' WHERE project_id = ? AND id = ?",
                "DELETE FROM knowledge_notes WHERE project_id = ? AND id = ?",
            ):
                with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                    connection.execute(statement, key)
        with self.db.read(self.project) as repos:
            self.assertEqual(repos.notes.get(self.main.id, record.id), record)

    def test_queue_uses_snapshot_leases_and_fences_a_stale_claim(self):
        intake = self.intake.ingest(self._input())
        now = intake.original.created_at
        with self.db.transaction(self.project) as repos:
            self.assertIsNone(repos.notes.claim(self.feature.id, now=now))
            first = repos.notes.claim(self.main.id, now=now, lease_seconds=1)
            self.assertIsNone(repos.notes.claim(self.main.id, now=now))
        self.assertEqual((first.id, first.attempts), (intake.extraction.id, 1))
        later = now + timedelta(seconds=1)
        with Database(self.path).transaction(self.project) as repos:
            second = repos.notes.claim(self.main.id, now=later, lease_seconds=1)
            self.assertNotEqual(second.lease_id, first.lease_id)
            self.assertEqual(second.attempts, 2)
            with self.assertRaisesRegex(ValueError, "stale or expired"):
                repos.notes.finish(first, now=later, succeeded=True)
            self.assertEqual(repos.notes.finish(second, now=later, succeeded=True).state, "completed")
        duplicate = self.intake.ingest(self._input())
        self.assertFalse(duplicate.created)
        self.assertEqual(duplicate.extraction.state, "completed")

    def test_expired_extraction_attempts_exhaust_a_fixed_budget(self):
        result = self.intake.ingest(self._input())
        now = result.original.created_at
        with self.db.transaction(self.project) as repos:
            for attempt in range(3):
                lease = repos.notes.claim(self.main.id, now=now + timedelta(seconds=attempt), lease_seconds=1)
                self.assertEqual(lease.attempts, attempt + 1)
            self.assertIsNone(repos.notes.claim(self.main.id, now=now + timedelta(seconds=3)))
            failed = repos.notes.for_original(self.main.id, result.original.id)
            self.assertEqual(failed.state, "failed")
            self.assertIsNone(failed.lease_id)
