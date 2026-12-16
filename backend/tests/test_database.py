"""Offline checks for the SQLite boundary and transactional outbox."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.contracts.domain import Evidence, GraphRecord, Project, Snapshot, SourceSpan, Task, Usage
from app.contracts.ports import AttemptIdentity, Grant
from app.db import Attempt, Database, Entity, Policy, Ref, Run, WriteConflict
from app.db.database import MIGRATIONS

MAIN = "refs/heads/main"
FEATURE = "refs/heads/feature"
NOW = datetime(2026, 11, 29, tzinfo=timezone.utc)


class DatabaseTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "test.sqlite3"
        self.db = Database(self.path)
        self.db.migrate()
        self.first = self.project("First")
        self.second = self.project("Second")

    def project(self, title):
        project = Project(
            id=uuid4(), repo_root=str(self.path.parent / title), integration_ref=MAIN,
            goal=title, policy_version=1,
        )
        with self.db.transaction(project.id) as repos:
            repos.projects.add(project)
        return project.id

    def snapshot(self, project, ref=MAIN):
        return Snapshot(id=uuid4(), project_id=project, ref=ref, commit_sha="a" * 40)

    def task(self, project, **fields):
        return Task(
            id=uuid4(), project_id=project, title="Index Python", target_ref=MAIN,
            acceptance=("Find definitions",), **fields,
        )

    def evidence(self, snapshot):
        return Evidence(
            id=uuid4(), project_id=snapshot.project_id, snapshot_id=snapshot.id, kind="source",
            content_hash="b" * 64, span=SourceSpan(path="src/main.py", start_line=2, end_line=4),
        )

    def fact(self, snapshot, entity, evidence):
        return GraphRecord(
            id=uuid4(), project_id=snapshot.project_id, snapshot_id=snapshot.id, layer="structural",
            subject_id=entity.id, predicate="defines", value={"symbol": "run"},
            evidence_ids=(evidence.id,), status="observed", revision=1,
        )

    def test_migration_is_atomic_idempotent_and_persists_wal(self):
        self.db.migrate()
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], len(MIGRATIONS))
            self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        broken = self.path.with_suffix(".sql")
        broken.write_text(
            "CREATE TABLE must_rollback (id INTEGER);\nTHIS DOES NOT PARSE;\n", encoding="utf-8",
        )
        with patch("app.db.database.MIGRATIONS", (*MIGRATIONS, broken)):
            with self.assertRaises(sqlite3.OperationalError):
                self.db.migrate()
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], len(MIGRATIONS))
            self.assertIsNone(connection.execute(
                "SELECT name FROM sqlite_master WHERE name = 'must_rollback'"
            ).fetchone())

    def test_merge_preserves_legacy_main_and_desktop_databases(self):
        # Both histories diverged after version 8. Exercise every overlapping
        # version, including desktop 14 and the new main 14 with both tables.
        histories = {
            "main": MIGRATIONS[:14],
            "desktop": MIGRATIONS[:8] + MIGRATIONS[13:19],
        }
        for name, history in histories.items():
            for version in range(9, len(history) + 1):
                with self.subTest(history=name, version=version):
                    db = Database(self.path.with_name(f"{name}-{version}.sqlite3"))
                    with patch("app.db.database.MIGRATIONS", history[:version]):
                        db.migrate()
                    project = Project(
                        id=uuid4(), repo_root=str(db.path.parent), integration_ref=MAIN,
                        goal="Retain project", policy_version=1,
                    )
                    with db.transaction(project.id) as repos:
                        repos.projects.add(project)
                        if name == "main":
                            repos.connection.execute(
                                "INSERT INTO knowledge_watches(project_id, ref, head) VALUES (?, ?, ?)",
                                (str(project.id), MAIN, "a" * 40),
                            )
                    db.migrate()
                    db.migrate()
                    with db.read(project.id) as repos:
                        self.assertEqual(repos.projects.get(), project)
                        sql = repos.connection.execute
                        self.assertEqual(sql("PRAGMA user_version").fetchone()[0], len(MIGRATIONS))
                        self.assertFalse(sql("PRAGMA foreign_key_check").fetchall())
                        self.assertEqual(sql("SELECT count(*) FROM knowledge_watches").fetchone()[0],
                                         int(name == "main"))
                        for table in ("local_proposals", "worker_queue", "verification_runs",
                                      "context_manifests", "graph_facts"):
                            self.assertEqual(sql(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    def test_roundtrips_run_task_attempt_policy_grant_and_usage(self):
        project = self.first
        run = Run(id=uuid4(), project_id=project, created_at=NOW, budgets={"requests": 2})
        draft = self.task(project, run_id=run.id)
        task = self.task(project, run_id=run.id, dependency_ids=(draft.id,))
        snapshot = self.snapshot(project)
        attempt = Attempt(
            id=uuid4(), project_id=project, task_id=task.id, run_id=run.id,
            snapshot_id=snapshot.id, created_at=NOW,
        )
        policy = Policy(project_id=project, version=1, rules=({"allow": "read-code"},), created_at=NOW)
        grant = Grant(
            id=uuid4(), identity=AttemptIdentity(
                project_id=project, task_id=task.id, attempt_id=attempt.id, snapshot_id=snapshot.id,
            ), capability_ids=("read-code",), allowed_paths=("src/main.py",),
            argument_constraints={"read-code": {"max_bytes": 4096}}, policy_version=1,
            expires_at=NOW + timedelta(minutes=2), state="active",
        )
        usage = Usage(
            call_id=uuid4(), category="routing", provider="test", model="stub", count_source="unknown",
            duration_ms=3,
        )
        with self.db.transaction(project) as repos:
            repos.runs.add(run)
            repos.tasks.add(task)  # The FK allows forward references in one plan.
            repos.tasks.add(draft)
            repos.snapshots.add(snapshot)
            repos.attempts.add(attempt)
            repos.policies.add(policy)
            repos.grants.add(grant)
            repos.usage.add(usage, attempt_id=attempt.id)
            self.assertEqual(repos.grants.get(grant.id), grant)
            self.assertTrue(repos.grants.revoke(grant.id))
            self.assertFalse(repos.grants.revoke(grant.id))
            event = repos.events.append(
                "capability.revoked", {"grant": str(grant.id)}, snapshot_id=snapshot.id, run_id=run.id,
            )

        reopened = Database(self.path)
        with reopened.read(project) as repos:
            self.assertEqual(repos.runs.get(run.id), run)
            self.assertEqual(repos.tasks.get(task.id), task)
            self.assertCountEqual(repos.tasks.for_ref(MAIN), [draft, task])
            self.assertEqual(repos.attempts.for_task(task.id), [attempt])
            self.assertEqual(repos.snapshots.for_ref(MAIN), [snapshot])
            self.assertEqual(repos.policies.get(1), policy)
            self.assertEqual(repos.grants.for_attempt(attempt.id)[0].state, "revoked")
            self.assertEqual(repos.usage.for_attempt(attempt.id), [usage])
            self.assertEqual(repos.events.after(), [event])
            self.assertEqual(event.ref, MAIN)
        with reopened.read(self.second) as repos:
            self.assertIsNone(repos.grants.get(grant.id))
            self.assertIsNone(repos.runs.get(run.id))
            self.assertEqual(repos.events.after(), [])

    def test_caught_failures_do_not_commit_partial_repository_writes(self):
        task = self.task(self.first)
        with self.db.transaction(self.first) as repos:
            repos.tasks.add(task)
            invalid = task.model_copy(update={"version": 2, "title": "Bad", "dependency_ids": (task.id,)})
            with self.assertRaises(sqlite3.IntegrityError):
                repos.tasks.update(invalid, expected_version=1)
            self.assertEqual(repos.tasks.get(task.id), task)
            updated = task.model_copy(update={"version": 2, "title": "Changed"})
            repos.tasks.update(updated, expected_version=1)
            with self.assertRaises(WriteConflict):
                repos.tasks.update(invalid, expected_version=1)
        with self.db.read(self.first) as repos:
            self.assertEqual(repos.tasks.get(task.id), updated)

    def test_failed_commit_rolls_back_foreign_task_and_event(self):
        foreign_task = self.task(self.second)
        with self.db.transaction(self.second) as repos:
            repos.tasks.add(foreign_task)
            repos.events.append("task.changed", {"title": foreign_task.title})
        dependent = self.task(self.first, dependency_ids=(foreign_task.id,))
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db.transaction(self.first) as repos:
                self.assertIsNone(repos.tasks.get(foreign_task.id))
                with self.assertRaises(ValueError):
                    repos.tasks.add(foreign_task)
                repos.tasks.add(dependent)
                repos.events.append("task.changed", {"title": dependent.title})
        with self.db.read(self.first) as repos:
            self.assertIsNone(repos.tasks.get(dependent.id))
            self.assertEqual(repos.events.after(), [])
        with self.db.transaction(self.first) as repos:
            self.assertEqual(repos.events.append("task.changed", {}).seq, 1)

    def test_scoped_graph_references_and_ref_history(self):
        project = self.first
        main, branch = self.snapshot(project), self.snapshot(project, FEATURE)
        main_et, branch_et = self.evidence(main), self.evidence(branch)
        entity = Entity(id=uuid4(), project_id=project, kind="function", canonical_key="main:run")
        main_fact, branch_fact = self.fact(main, entity, main_et), self.fact(branch, entity, branch_et)
        later = Ref(
            project_id=project, full_ref=MAIN, observed_at=NOW + timedelta(microseconds=1),
            observed_head_sha="c" * 40, state="active",
        )
        earlier = Ref(
            project_id=project, full_ref=MAIN, observed_at=NOW, observed_head_sha=main.commit_sha,
            state="active",
        )
        with self.db.transaction(project) as repos:
            repos.refs.observe(later)
            repos.refs.observe(earlier)
            self.assertEqual(repos.refs.get(MAIN), later)
            self.assertEqual(repos.refs.history(MAIN), [earlier, later])
            for snapshot in (main, branch):
                repos.snapshots.add(snapshot)
            for evidence in (main_et, branch_et):
                repos.evidence.add(evidence)
            repos.entities.add(entity)
            repos.graph.add(main_fact)
            repos.graph.add(branch_fact)
            with self.assertRaisesRegex(ValueError, "record snapshot"):
                repos.graph.add(self.fact(main, entity, branch_et))
            with self.assertRaisesRegex(ValueError, "same fact and scope"):
                repos.graph.add(self.fact(main, entity, main_et).model_copy(
                    update={"supersedes_id": branch_fact.id, "revision": 2},
                ))
            duplicate_links = self.fact(main, entity, main_et).model_copy(
                update={"evidence_ids": (main_et.id, main_et.id)},
            )
            with self.assertRaises(sqlite3.IntegrityError):
                repos.graph.add(duplicate_links)
            self.assertIsNone(repos.graph.get(duplicate_links.id))
            with self.assertRaisesRegex(ValueError, "snapshot and ref"):
                repos.events.append("graph.index.changed", {}, ref=FEATURE, snapshot_id=main.id)

        with self.db.read(project) as repos:
            self.assertEqual(repos.graph.for_snapshot(main.id), [main_fact])
            self.assertEqual(repos.graph.for_snapshot(branch.id), [branch_fact])

    def test_project_intent_requires_decision_evidence_and_explicit_query(self):
        snapshot = self.snapshot(self.first)
        approval = uuid4()
        evidence = Evidence(
            id=uuid4(), project_id=self.first, snapshot_id=snapshot.id,
            kind="decision", source_id=approval, content_hash="d" * 64,
        )
        entity = Entity(id=uuid4(), project_id=self.first, kind="decision", canonical_key="database")
        fact = GraphRecord(
            id=uuid4(), project_id=self.first, approved_decision_id=approval, layer="intentional",
            subject_id=entity.id, predicate="uses", value="SQLite", evidence_ids=(evidence.id,),
            status="verified", revision=1,
        )
        with self.db.transaction(self.first) as repos:
            repos.snapshots.add(snapshot)
            repos.evidence.add(evidence)
            repos.entities.add(entity)
            with self.assertRaisesRegex(ValueError, "approved decision"):
                repos.graph.add(fact.model_copy(update={"approved_decision_id": uuid4()}))
            repos.graph.add(fact)
            self.assertEqual(repos.graph.for_snapshot(snapshot.id), [])
            self.assertEqual(repos.graph.for_snapshot(snapshot.id, include_project_intent=True), [fact])
            self.assertEqual(repos.graph.for_snapshot(uuid4(), include_project_intent=True), [])

    def test_wal_read_view_and_concurrent_sequences(self):
        with self.db.read(self.first) as reading:
            self.assertEqual(reading.events.after(), [])

            def append(value):
                with self.db.transaction(self.first) as writing:
                    return writing.events.append("task.changed", {"value": value}).seq

            with ThreadPoolExecutor(max_workers=4) as workers:
                self.assertCountEqual(workers.map(append, range(8)), range(1, 9))
            self.assertEqual(reading.events.after(), [])
            with self.assertRaises(sqlite3.OperationalError):
                reading.events.append("task.changed", {})
        with self.db.read(self.first) as reading:
            self.assertEqual([event.seq for event in reading.events.after(4, limit=2)], [5, 6])

    def test_reopens_after_interrupted_writer_without_uncommitted_events(self):
        script = """
import os
from pathlib import Path
import sys
from uuid import UUID
from app.db import Database

with Database(Path(sys.argv[1])).transaction(UUID(sys.argv[2])) as repos:
    repos.events.append('task.changed', {'uncommitted': True})
    os._exit(19)
"""
        result = subprocess.run(
            [sys.executable, "-B", "-c", script, str(self.path), str(self.first)], check=False,
        )
        self.assertEqual(result.returncode, 19)
        self.db.migrate()
        with self.db.transaction(self.first) as repos:
            self.assertEqual(repos.events.after(), [])
            self.assertEqual(repos.events.append("task.changed", {"recovered": True}).seq, 1)
