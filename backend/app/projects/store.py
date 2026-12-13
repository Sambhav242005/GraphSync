"""Planning and repository identity storage within a project transaction."""

import json
import sqlite3
from uuid import UUID

from app.contracts.domain import Project

from .models import Plan


class ProjectStore:
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        self._connection = connection
        self._scope = str(project_id)

    def list_projects(self) -> tuple[Project, ...]:
        """Enumerate projects for the authenticated local operator."""
        return tuple(Project.model_validate(dict(row)) for row in self._connection.execute(
            "SELECT * FROM projects ORDER BY repo_root, id"
        ))

    def by_repository(self, repo_key: str) -> Project | None:
        row = self._connection.execute(
            """SELECT projects.* FROM projects JOIN project_identities ON project_identities.project_id = projects.id
               WHERE project_identities.repo_key = ?""", (repo_key,),
        ).fetchone()
        return Project.model_validate(dict(row)) if row is not None else None

    def set_repository_identity(self, repo_key: str) -> None:
        self._connection.execute(
            "INSERT INTO project_identities(project_id, repo_key) VALUES (?, ?)",
            (self._scope, repo_key),
        )

    def _decode(self, row: sqlite3.Row) -> Plan:
        draft = json.loads(row["draft"])
        # Plans written before per-task harnesses were local-only. Do not reinterpret
        # that historical approval as permission to send a task to a hosted account.
        for task in draft["tasks"]:
            task.setdefault("harness", "ollama")
        return Plan.model_validate({**dict(row), "draft": draft})

    def _fields(self, plan: Plan) -> dict:
        fields = plan.model_dump(mode="json")
        if fields["project_id"] != self._scope:
            raise ValueError("Plan is outside the transaction scope")
        fields["draft"] = plan.draft.model_dump_json()
        return fields

    def add_plan(self, plan: Plan) -> None:
        self._connection.execute(
            """INSERT INTO project_plans(project_id, id, state, version, draft, created_at, approved_at)
               VALUES (:project_id, :id, :state, :version, :draft, :created_at, :approved_at)""",
            self._fields(plan),
        )

    def update_draft(self, plan: Plan, expected_version: int) -> bool:
        result = self._connection.execute(
            """UPDATE project_plans SET version = :version, state = :state, draft = :draft,
               approved_at = :approved_at WHERE project_id = :project_id AND id = :id
               AND version = :expected_version AND state = 'draft'""",
            {**self._fields(plan), "expected_version": expected_version},
        )
        return result.rowcount == 1

    def plan(self, plan_id: UUID) -> Plan | None:
        row = self._connection.execute(
            "SELECT * FROM project_plans WHERE project_id = ? AND id = ?", (self._scope, str(plan_id)),
        ).fetchone()
        return self._decode(row) if row is not None else None

    def plans(self) -> tuple[Plan, ...]:
        return tuple(self._decode(row) for row in self._connection.execute(
            "SELECT * FROM project_plans WHERE project_id = ? ORDER BY created_at, id", (self._scope,),
        ))

    def run_for_key(self, idempotency_key: str) -> sqlite3.Row | None:
        return self._connection.execute(
            "SELECT * FROM project_run_starts WHERE project_id = ? AND idempotency_key = ?",
            (self._scope, idempotency_key),
        ).fetchone()

    def run_for_plan(self, plan_id: UUID) -> sqlite3.Row | None:
        return self._connection.execute(
            "SELECT * FROM project_run_starts WHERE project_id = ? AND plan_id = ?",
            (self._scope, str(plan_id)),
        ).fetchone()

    def add_run_start(self, plan: Plan, key: str, run_id: UUID, snapshot_id: UUID) -> None:
        self._connection.execute(
            """INSERT INTO project_run_starts(project_id, plan_id, plan_version, idempotency_key,
                                               run_id, integration_snapshot_id)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (self._scope, str(plan.id), plan.version, key, str(run_id), str(snapshot_id)),
        )

    def add_branch_input(self, run_id: UUID, ref: str, snapshot_id: UUID) -> None:
        self._connection.execute(
            "INSERT INTO run_branch_inputs(project_id, run_id, ref, snapshot_id) VALUES (?, ?, ?, ?)",
            (self._scope, str(run_id), ref, str(snapshot_id)),
        )

    def branch_input(self, run_id: UUID, ref: str) -> UUID | None:
        row = self._connection.execute(
            "SELECT snapshot_id FROM run_branch_inputs WHERE project_id = ? AND run_id = ? AND ref = ?",
            (self._scope, str(run_id), ref),
        ).fetchone()
        return UUID(row["snapshot_id"]) if row else None
