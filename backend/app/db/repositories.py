"""Typed persistence operations for a single project."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import sqlite3
from uuid import UUID

from pydantic import JsonValue

from app.contracts.domain import (
    BranchRef, Contract, Event, EventKind, Evidence, GraphRecord, Project, Snapshot, Task, Usage,
)
from app.contracts.ports import Grant
from app.knowledge.semantic_store import SemanticStore
from app.projects.store import ProjectStore

from .capability_audit import CapabilityAudit
from .contexts import WorkerContexts
from .extraction_results import ExtractionResults
from .merge_candidates import MergeCandidates
from .notes import KnowledgeNotes
from .project_skills import SkillSelections
from .records import Attempt, Entity, LocalCandidate, LocalOutput, LocalProposal, Policy, Ref, Run
from .verification import VerificationRecords
from .workers import Workers
from .workspaces import Workspaces


class WriteConflict(ValueError):
    """An optimistic update no longer matches its expected version."""


@contextmanager
def _savepoint(connection: sqlite3.Connection) -> Iterator[None]:
    connection.execute("SAVEPOINT repository_write")
    try:
        yield
    except BaseException:
        connection.execute("ROLLBACK TO repository_write")
        raise
    finally:
        connection.execute("RELEASE repository_write")


class _Rows[Record: Contract, Key]:
    """Maps an internal table to its contract and scopes every operation."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        project_id: UUID,
        table: str,
        model: type[Record],
        *,
        key: str = "id",
        json_columns: tuple[str, ...] = (),
    ) -> None:
        self.connection = connection
        self.project_id = project_id
        self.scope = str(project_id)
        self.table = table
        self.model = model
        self.key = key
        self.json_columns = json_columns

    def _encode(self, record: Record) -> dict:
        fields = record.model_dump(mode="json")
        for column in self.json_columns:
            value = fields[column]
            if value is not None:
                fields[column] = json.dumps(value, allow_nan=False)
        return fields

    def _decode_fields(self, row: sqlite3.Row) -> dict:
        fields = dict(row)
        for column in self.json_columns:
            if fields[column] is not None:
                fields[column] = json.loads(fields[column])
        return fields

    def _decode(self, row: sqlite3.Row) -> Record:
        fields = self._decode_fields(row)
        return self.model.model_validate({name: fields[name] for name in self.model.model_fields})

    def _insert(self, fields: dict) -> None:
        if fields["project_id"] != self.scope:
            raise ValueError("Record is outside the transaction scope")
        columns = ", ".join(fields)
        placeholders = ", ".join(f":{column}" for column in fields)
        self.connection.execute(f"INSERT INTO {self.table} ({columns}) VALUES ({placeholders})", fields)

    def _rows(self, condition: str = "", parameters: tuple = ()) -> Iterator[sqlite3.Row]:
        return iter(self.connection.execute(
            f"SELECT * FROM {self.table} WHERE project_id = ? {condition} ORDER BY {self.key}",
            (self.scope, *parameters),
        ))

    def add(self, record: Record) -> None:
        self._insert(self._encode(record))

    def _replace(self, record: Record, columns: tuple[str, ...]) -> None:
        fields = self._encode(record)
        if fields["project_id"] != self.scope:
            raise ValueError("Record is outside the transaction scope")
        assignments = ", ".join(f"{column} = :{column}" for column in columns)
        row = self.connection.execute(
            f"UPDATE {self.table} SET {assignments} WHERE project_id = :project_id AND {self.key} = :{self.key}",
            fields,
        )
        if row.rowcount != 1:
            raise WriteConflict("Record does not exist in the project")

    def get(self, key: Key) -> Record | None:
        row = next(self._rows(f"AND {self.key} = ?", (str(key),)), None)
        return self._decode(row) if row is not None else None

    def list(self) -> list[Record]:
        return [self._decode(row) for row in self._rows()]


class Projects:
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        self._connection = connection
        self._project_id = project_id

    def add(self, project: Project) -> None:
        if project.id != self._project_id:
            raise ValueError("Project is outside the transaction scope")
        self._connection.execute(
            """INSERT INTO projects(id, repo_root, integration_ref, goal, policy_version)
               VALUES (:id, :repo_root, :integration_ref, :goal, :policy_version)""",
            project.model_dump(mode="json"),
        )

    def get(self) -> Project | None:
        row = self._connection.execute(
            "SELECT * FROM projects WHERE id = ?", (str(self._project_id),)
        ).fetchone()
        return Project.model_validate(dict(row)) if row is not None else None

    def activate_policy(self, version: int, *, expected_version: int) -> None:
        if version <= expected_version:
            raise ValueError("Policy versions must advance")
        cursor = self._connection.execute(
            """UPDATE projects SET policy_version = ? WHERE id = ? AND policy_version = ?
               AND EXISTS (SELECT 1 FROM policies WHERE project_id = projects.id AND version = ?)""",
            (version, str(self._project_id), expected_version, version),
        )
        if cursor.rowcount != 1:
            raise WriteConflict("Project or policy version changed")


class Tasks(_Rows[Task, UUID]):
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        super().__init__(connection, project_id, "tasks", Task, json_columns=("acceptance", "planned_paths"))

    def _encode(self, record: Task) -> dict:
        fields = super()._encode(record)
        del fields["dependency_ids"]
        return fields

    def _decode(self, row: sqlite3.Row) -> Task:
        fields = self._decode_fields(row)
        fields["dependency_ids"] = [
            dependency[0] for dependency in self.connection.execute(
                """SELECT dependency_id FROM task_dependencies
                   WHERE project_id = ? AND task_id = ? ORDER BY position""",
                (self.scope, row["id"]),
            )
        ]
        return Task.model_validate(fields)

    def _add_dependencies(self, record: Task) -> None:
        self.connection.executemany(
            """INSERT INTO task_dependencies(project_id, task_id, dependency_id, position)
               VALUES (?, ?, ?, ?)""",
            (
                (self.scope, str(record.id), str(dependency), position)
                for position, dependency in enumerate(record.dependency_ids)
            ),
        )

    def add(self, record: Task) -> None:
        with _savepoint(self.connection):
            super().add(record)
            self._add_dependencies(record)

    def update(self, record: Task, *, expected_version: int) -> None:
        if record.project_id != self.project_id:
            raise ValueError("Record is outside the transaction scope")
        if record.version != expected_version + 1:
            raise ValueError("A task update must advance its version by one")
        fields = self._encode(record)
        columns = ", ".join(f"{key} = :{key}" for key in fields if key not in {"id", "project_id"})
        with _savepoint(self.connection):
            cursor = self.connection.execute(
                f"UPDATE tasks SET {columns} WHERE project_id = :project_id AND id = :id AND version = :expected",
                {**fields, "expected": expected_version},
            )
            if cursor.rowcount != 1:
                raise WriteConflict("Task version changed")
            self.connection.execute(
                "DELETE FROM task_dependencies WHERE project_id = ? AND task_id = ?",
                (self.scope, str(record.id)),
            )
            self._add_dependencies(record)

    def for_ref(self, ref: BranchRef) -> list[Task]:
        return [self._decode(row) for row in self._rows("AND target_ref = ?", (ref,))]


class Snapshots(_Rows[Snapshot, UUID]):
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        super().__init__(connection, project_id, "snapshots", Snapshot)

    def for_ref(self, ref: BranchRef) -> list[Snapshot]:
        return [self._decode(row) for row in self._rows("AND ref = ?", (ref,))]

    def indexed_history(self, ref: BranchRef) -> list[Snapshot]:
        rows = self.connection.execute("""
            SELECT s.* FROM events e JOIN snapshots s
            ON s.project_id = e.project_id AND s.id = e.snapshot_id AND s.ref = e.ref
            WHERE e.project_id = ? AND e.ref = ? AND e.kind = 'graph.index.changed'
            AND s.state IN ('ready', 'partial') AND s.overlay_hash IS NULL
            ORDER BY e.seq DESC LIMIT 30""", (self.scope, ref))
        return [self._decode(row) for row in rows]

    def publish_graph(self, record: Snapshot, *, expected_revision: int) -> None:
        if record.project_id != self.project_id or record.graph_revision != expected_revision + 1 or (
            record.state not in {"ready", "partial"}
        ):
            raise ValueError("Graph publication requires a newer revision in the transaction scope")
        result = self.connection.execute(
            """UPDATE snapshots SET graph_revision=:graph_revision, state=:state
               WHERE project_id=:project_id AND id=:id AND ref=:ref AND commit_sha=:commit_sha
                 AND worktree_id IS :worktree_id AND overlay_hash IS :overlay_hash
                 AND overlay_generation IS :overlay_generation AND graph_revision=:expected_revision
                 AND state <> 'unavailable'""",
            {**record.model_dump(mode="json"), "expected_revision": expected_revision},
        )
        if result.rowcount != 1:
            raise WriteConflict("This snapshot has a newer graph revision or is unavailable")


class Runs(_Rows[Run, UUID]):
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        super().__init__(connection, project_id, "runs", Run, json_columns=("budgets",))

    def update(self, record: Run) -> None:
        current = self.get(record.id)
        if current is not None and current.created_at != record.created_at:
            raise ValueError("Run creation time is immutable")
        self._replace(record, ("state", "budgets", "finished_at"))


class LocalCandidates(_Rows[LocalCandidate, UUID]):
    def __init__(self, connection: sqlite3.Connection, project_id: UUID):
        super().__init__(connection, project_id, "local_candidates", LocalCandidate, key="candidate_id")

    def latest(self, attempt_id: UUID) -> LocalCandidate | None:
        row = self.connection.execute(
            """SELECT * FROM local_candidates WHERE project_id = ? AND attempt_id = ?
               ORDER BY task_version DESC LIMIT 1""", (self.scope, str(attempt_id)),
        ).fetchone()
        return self._decode(row) if row else None


class Attempts(_Rows[Attempt, UUID]):
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        super().__init__(connection, project_id, "attempts", Attempt)

    def add(self, record: Attempt) -> None:
        task = self.connection.execute(
            "SELECT run_id FROM tasks WHERE project_id = ? AND id = ?",
            (self.scope, str(record.task_id)),
        ).fetchone()
        snapshot = self.connection.execute(
            "SELECT worktree_id FROM snapshots WHERE project_id = ? AND id = ?",
            (self.scope, str(record.snapshot_id)),
        ).fetchone()
        if task is None or snapshot is None:
            raise ValueError("Attempt task and snapshot must belong to the project")
        if task["run_id"] is not None and task["run_id"] != (str(record.run_id) if record.run_id else None):
            raise ValueError("Attempt run must match its task's run")
        if snapshot["worktree_id"] is not None and snapshot["worktree_id"] != (
            str(record.worktree_id) if record.worktree_id else None
        ):
            raise ValueError("Attempt worktree must match its snapshot's worktree")
        super().add(record)

    def update(self, record: Attempt) -> None:
        current = self.get(record.id)
        if current is not None and (
            current.task_id, current.run_id, current.snapshot_id, current.worktree_id, current.created_at
        ) != (record.task_id, record.run_id, record.snapshot_id, record.worktree_id, record.created_at):
            raise ValueError("Attempt scope and creation time are immutable")
        self._replace(record, (
            "agent_id", "session_id", "state", "provider", "model", "context_manifest_id", "finished_at",
        ))

    def recent(self, snapshot_id: UUID, provider: str) -> list[Attempt]:
        rows = self.connection.execute("""
            SELECT * FROM attempts WHERE project_id=? AND snapshot_id=? AND provider=?
            ORDER BY state IN ('running','paused') DESC, created_at DESC, id DESC LIMIT 101""",
            (self.scope, str(snapshot_id), provider))
        return [self._decode(row) for row in rows]

    def latest(self, task_id: UUID) -> Attempt | None:
        row = self.connection.execute("""
            SELECT * FROM attempts WHERE project_id=? AND task_id=?
            ORDER BY created_at DESC, id DESC LIMIT 1""", (self.scope, str(task_id))).fetchone()
        return self._decode(row) if row else None

    def for_task(self, task_id: UUID) -> list[Attempt]:
        return [self._decode(row) for row in self._rows("AND task_id = ?", (str(task_id),))]


class Refs(_Rows[Ref, str]):
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        super().__init__(connection, project_id, "refs", Ref, key="full_ref")

    def add(self, record: Ref) -> None:
        self.observe(record)

    def observe(self, record: Ref) -> None:
        if record.project_id != self.project_id:
            raise ValueError("Record is outside the transaction scope")
        fields = self._encode(record)
        fields["observed_at"] = record.observed_at.isoformat(timespec="microseconds")
        with _savepoint(self.connection):
            self.connection.execute(
                """INSERT INTO refs(project_id, full_ref, observed_head_sha, state, observed_at)
                   VALUES (:project_id, :full_ref, :observed_head_sha, :state, :observed_at)
                   ON CONFLICT (project_id, full_ref) DO UPDATE SET
                       observed_head_sha = excluded.observed_head_sha, state = excluded.state,
                       observed_at = excluded.observed_at
                   WHERE excluded.observed_at > refs.observed_at""",
                fields,
            )
            self.connection.execute(
                """INSERT INTO ref_observations(project_id, full_ref, observed_head_sha, state, observed_at)
                   VALUES (:project_id, :full_ref, :observed_head_sha, :state, :observed_at)""",
                fields,
            )

    def history(self, ref: BranchRef) -> list[Ref]:
        rows = self.connection.execute(
            """SELECT * FROM ref_observations WHERE project_id = ? AND full_ref = ?
               ORDER BY observed_at""", (self.scope, ref),
        )
        return [self._decode(row) for row in rows]


class EvidenceRows(_Rows[Evidence, UUID]):
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        super().__init__(connection, project_id, "evidence", Evidence, json_columns=("span",))

    def for_snapshot(self, snapshot_id: UUID) -> list[Evidence]:
        return [self._decode(row) for row in self._rows("AND snapshot_id = ?", (str(snapshot_id),))]


class Graph(_Rows[GraphRecord, UUID]):
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        super().__init__(connection, project_id, "graph_records", GraphRecord, json_columns=("value",))

    def _encode(self, record: GraphRecord) -> dict:
        fields = super()._encode(record)
        del fields["evidence_ids"]
        return fields

    def _decode(self, row: sqlite3.Row) -> GraphRecord:
        fields = self._decode_fields(row)
        fields["evidence_ids"] = [
            evidence[0] for evidence in self.connection.execute(
                """SELECT evidence_id FROM graph_evidence
                   WHERE project_id = ? AND record_id = ? ORDER BY position""",
                (self.scope, row["id"]),
            )
        ]
        return GraphRecord.model_validate(fields)

    def add(self, record: GraphRecord) -> None:
        if record.project_id != self.project_id:
            raise ValueError("Record is outside the transaction scope")
        evidence = [self.connection.execute(
            "SELECT snapshot_id, kind, source_id FROM evidence WHERE project_id = ? AND id = ?",
            (self.scope, str(evidence_id)),
        ).fetchone() for evidence_id in record.evidence_ids]
        if any(row is None for row in evidence):
            raise ValueError("Graph evidence must belong to the project")
        if record.snapshot_id is not None:
            if any(row["snapshot_id"] != str(record.snapshot_id) for row in evidence):
                raise ValueError("Graph evidence must belong to the record snapshot")
        elif not any(row["kind"] == "decision" and row["source_id"] == str(record.approved_decision_id)
                     for row in evidence):
            raise ValueError("Project-wide records require evidence of the approved decision")
        if record.supersedes_id is not None:
            prior = self.get(record.supersedes_id)
            if prior is None or (
                prior.snapshot_id, prior.layer, prior.subject_id, prior.predicate
            ) != (record.snapshot_id, record.layer, record.subject_id, record.predicate):
                raise ValueError("Superseded record must belong to the same fact and scope")
            if prior.revision >= record.revision:
                raise ValueError("Superseding record must advance the fact revision")
        with _savepoint(self.connection):
            super().add(record)
            self.connection.executemany(
                "INSERT INTO graph_evidence(project_id, record_id, evidence_id, position) VALUES (?, ?, ?, ?)",
                ((self.scope, str(record.id), str(evidence_id), index)
                 for index, evidence_id in enumerate(record.evidence_ids)),
            )

    def cached_index(self, ref: BranchRef):
        from app.ingestion.models import StructuralIndex
        row = self.connection.execute(
            "SELECT snapshot_id, observations FROM structural_cache WHERE project_id=? AND ref=?",
            (self.scope, ref)).fetchone()
        if row:
            data = StructuralIndex.model_validate_json(row["observations"])
            if (data.snapshot.project_id, data.snapshot.ref, str(data.snapshot.id)) != (
                    self.project_id, ref, row["snapshot_id"]):
                raise ValueError("Index cache scope changed")
            return data

    def cache_index(self, index):
        from app.cognition.redaction import redact_excerpt
        scope = index.snapshot
        if scope.project_id != self.project_id or scope.id != index.snapshot_id or scope.overlay_hash:
            raise ValueError("Only committed, project-scoped observations may be cached")
        # Never persist raw Git blobs or sensitive free-text labels in the reuse cache.
        files = [f for f in index.files if f.language and not redact_excerpt(f.path)[1]
                 and not any(redact_excerpt(label)[1] for r in f.records
                             for label in (r.name, r.target, r.container, *r.inputs, *r.outputs, *r.failures)
                             if label)]
        data = index.model_copy(update={"files": tuple(files), "spans": (), "unsupported_paths": ()})
        encoded = data.model_dump_json()
        if len(encoded.encode()) <= 16 * 1024 * 1024:
            self.connection.execute("""
                INSERT INTO structural_cache(project_id, ref, snapshot_id, observations) VALUES (?,?,?,?)
                ON CONFLICT(project_id, ref) DO UPDATE SET snapshot_id=excluded.snapshot_id,
                    observations=excluded.observations""", (self.scope, scope.ref, str(scope.id), encoded))

    def citing(self, snapshot_id: UUID, evidence_id: UUID) -> list[GraphRecord]:
        return [self._decode(row) for row in self.connection.execute("""
            SELECT g.* FROM graph_evidence e JOIN graph_records g
            ON e.project_id = g.project_id AND e.record_id = g.id
            WHERE e.project_id=? AND e.evidence_id=? AND g.snapshot_id=? AND g.layer='structural'""",
            (self.scope, str(evidence_id), str(snapshot_id)))]

    def layer(self, snapshot_id: UUID, layer: str) -> list[GraphRecord]:
        return [self._decode(row) for row in self._rows("AND snapshot_id = ? AND layer = ?",
                                                       (str(snapshot_id), layer))]

    def index_dependencies(self, record: GraphRecord, path: str, inputs: dict[str, str]):
        if record.project_id != self.project_id or record.layer != "semantic" or not record.snapshot_id:
            raise ValueError("Expected a semantic unit in this snapshot")
        self.connection.executemany("""
            INSERT INTO semantic_inputs(project_id, snapshot_id, record_id, path, dependency, content_hash)
            VALUES (?,?,?,?,?,?)""", ((self.scope, str(record.snapshot_id), str(record.id), path, p, digest)
                                        for p, digest in inputs.items()))

    def dependents(self, snapshot_id: UUID, path: str) -> list[str]:
        return [row[0] for row in self.connection.execute("""
            SELECT DISTINCT path FROM semantic_inputs WHERE project_id=? AND snapshot_id=? AND dependency=?
            AND path<>? ORDER BY path""", (self.scope, str(snapshot_id), path, path))]

    def facts(self, snapshot_id: UUID) -> list[GraphRecord]:
        if self.connection.execute(
            "SELECT 1 FROM snapshots WHERE project_id = ? AND id = ?", (self.scope, str(snapshot_id))
        ).fetchone() is None:
            return []
        return [self._decode(row) for row in self._rows(
            "AND (snapshot_id = ? OR snapshot_id IS NULL) AND layer IN ('intentional','operational')",
            (str(snapshot_id),))]

    def for_snapshot(self, snapshot_id: UUID, *, include_project_intent: bool = False) -> list[GraphRecord]:
        if include_project_intent and self.connection.execute(
            "SELECT 1 FROM snapshots WHERE project_id = ? AND id = ?",
            (self.scope, str(snapshot_id)),
        ).fetchone() is None:
            return []
        predicate = "AND (snapshot_id = ? OR snapshot_id IS NULL)" if include_project_intent else "AND snapshot_id = ?"
        return [self._decode(row) for row in self._rows(predicate, (str(snapshot_id),))]


class Grants(_Rows[Grant, UUID]):
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        super().__init__(
            connection, project_id, "grants", Grant,
            json_columns=("capability_ids", "allowed_paths", "argument_constraints"),
        )

    def _encode(self, record: Grant) -> dict:
        fields = super()._encode(record)
        fields.update(fields.pop("identity"))
        return fields

    def _decode(self, row: sqlite3.Row) -> Grant:
        fields = self._decode_fields(row)
        fields["identity"] = {
            column: fields.pop(column) for column in ("project_id", "task_id", "attempt_id", "snapshot_id")
        }
        return Grant.model_validate(fields)

    def recent(self, snapshot_id: UUID) -> list[Grant]:
        rows = self.connection.execute(
            """SELECT * FROM grants WHERE project_id=? AND snapshot_id=?
               ORDER BY rowid DESC LIMIT 100""", (self.scope, str(snapshot_id)))
        return [self._decode(row) for row in rows]

    def for_attempt(self, attempt_id: UUID) -> list[Grant]:
        return [self._decode(row) for row in self._rows("AND attempt_id = ?", (str(attempt_id),))]

    def revoke(self, grant_id: UUID) -> bool:
        row = self.connection.execute(
            "UPDATE grants SET state = 'revoked' WHERE project_id = ? AND id = ? AND state = 'active'",
            (self.scope, str(grant_id)),
        )
        return row.rowcount == 1


class UsageRows(_Rows[Usage, UUID]):
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        super().__init__(connection, project_id, "usage", Usage, key="call_id")

    def add(self, record: Usage, *, attempt_id: UUID | None = None) -> None:
        self._insert({
            **self._encode(record), "project_id": self.scope,
            "attempt_id": str(attempt_id) if attempt_id is not None else None,
        })

    def for_attempt(self, attempt_id: UUID) -> list[Usage]:
        return [self._decode(row) for row in self._rows("AND attempt_id = ?", (str(attempt_id),))]


class Events:
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        self._connection = connection
        self._project_id = project_id

    def append(
        self,
        kind: EventKind,
        payload: dict[str, JsonValue],
        *,
        run_id: UUID | None = None,
        ref: BranchRef | None = None,
        snapshot_id: UUID | None = None,
        graph_revision: int | None = None,
        actor_id: UUID | None = None,
        timestamp: datetime | None = None,
    ) -> Event:
        if snapshot_id is not None:
            snapshot = self._connection.execute(
                "SELECT ref FROM snapshots WHERE project_id = ? AND id = ?",
                (str(self._project_id), str(snapshot_id)),
            ).fetchone()
            if snapshot is None or (ref is not None and snapshot["ref"] != ref):
                raise ValueError("Event snapshot and ref must match the project scope")
            ref = snapshot["ref"]
        seq = self._connection.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 FROM events WHERE project_id = ?",
            (str(self._project_id),),
        ).fetchone()[0]
        event = Event(
            seq=seq, project_id=self._project_id, run_id=run_id, kind=kind, ref=ref,
            snapshot_id=snapshot_id, graph_revision=graph_revision, actor_id=actor_id,
            payload=payload, timestamp=timestamp or datetime.now(timezone.utc),
        )
        fields = event.model_dump(mode="json")
        fields["payload"] = json.dumps(fields["payload"], allow_nan=False)
        self._connection.execute(
            """INSERT INTO events(project_id, seq, run_id, kind, ref, snapshot_id,
                                  graph_revision, actor_id, payload, timestamp)
               VALUES (:project_id, :seq, :run_id, :kind, :ref, :snapshot_id,
                       :graph_revision, :actor_id, :payload, :timestamp)""",
            fields,
        )
        return event

    def after(self, seq: int = 0, *, limit: int = 100) -> list[Event]:
        """Replay committed events after a project-local cursor."""
        if seq < 0 or not 1 <= limit <= 1_000:
            raise ValueError("Expected a nonnegative cursor and a page size of 1 through 1000")
        rows = self._connection.execute(
            """SELECT * FROM events WHERE project_id = ? AND seq > ?
               ORDER BY seq LIMIT ?""",
            (str(self._project_id), seq, limit),
        )
        return [
            Event.model_validate({**dict(row), "payload": json.loads(row["payload"])})
            for row in rows
        ]

    def head(self) -> int:
        """Return the latest project-local sequence in this transaction."""
        return self._connection.execute(
            "SELECT COALESCE(MAX(seq), 0) FROM events WHERE project_id = ?", (str(self._project_id),),
        ).fetchone()[0]


class UnitOfWork:
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        self.workers = Workers(connection, project_id)
        self.contexts = WorkerContexts(connection, project_id)
        self.connection = connection
        self.projects = Projects(connection, project_id)
        self.runs = Runs(connection, project_id)
        self.tasks = Tasks(connection, project_id)
        self.attempts = Attempts(connection, project_id)
        self.local_proposals = _Rows[LocalProposal, UUID](
            connection, project_id, "local_proposals", LocalProposal, key="attempt_id",
        )
        self.local_outputs = _Rows[LocalOutput, UUID](
            connection, project_id, "local_outputs", LocalOutput, key="attempt_id",
        )
        self.local_candidates = LocalCandidates(connection, project_id)
        self.refs = Refs(connection, project_id)
        self.snapshots = Snapshots(connection, project_id)
        self.entities = _Rows[Entity, UUID](connection, project_id, "entities", Entity)
        self.evidence = EvidenceRows(connection, project_id)
        self.graph = Graph(connection, project_id)
        self.policies = _Rows[Policy, int](
            connection, project_id, "policies", Policy, key="version", json_columns=("rules", "limits"),
        )
        self.grants = Grants(connection, project_id)
        self.usage = UsageRows(connection, project_id)
        self.events = Events(connection, project_id)
        self.verification = VerificationRecords(connection, project_id)
        self.workspaces = Workspaces(connection, project_id)
        self.planning = ProjectStore(connection, project_id)
        self.merge_candidates = MergeCandidates(connection, project_id)
        self.notes = KnowledgeNotes(connection, project_id)
        self.capability_audit = CapabilityAudit(connection, project_id)
        self.extractions = ExtractionResults(connection, project_id)
        self.skill_selections = SkillSelections(connection, project_id)
        self.semantic = SemanticStore(connection, project_id)
