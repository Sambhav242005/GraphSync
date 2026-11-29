"""Typed persistence operations for a single project."""

from datetime import datetime, timezone
import json
import sqlite3
from uuid import UUID

from pydantic import JsonValue

from app.contracts.domain import BranchRef, Event, EventKind, Project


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


class UnitOfWork:
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        self.projects = Projects(connection, project_id)
        self.events = Events(connection, project_id)
