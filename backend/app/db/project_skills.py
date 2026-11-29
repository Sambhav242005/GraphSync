"""Explicit, versioned owner/operator selection of discovered project skills."""

import sqlite3
from typing import Literal
from uuid import UUID

from app.contracts.domain import (
    BranchRef, Contract, ContentHash, Positive, RepoPath, UtcTimestamp,
)


class SkillSelection(Contract):
    """A decision about one skill at one project ref and exact source hash."""

    project_id: UUID
    ref: BranchRef
    path: RepoPath
    enabled: bool
    version: Positive
    content_hash: ContentHash
    actor: Literal["owner", "operator"]
    decided_at: UtcTimestamp


class SkillSelections:
    """Project-scoped selection rows written through the shared unit of work."""

    def __init__(self, connection: sqlite3.Connection, project_id: object) -> None:
        self._connection = connection
        self._scope = str(project_id)

    def get(self, ref: BranchRef, path: RepoPath) -> SkillSelection | None:
        row = self._connection.execute(
            """SELECT project_id, ref, path, enabled, version, content_hash, actor, decided_at
               FROM project_skill_selections WHERE project_id = ? AND ref = ? AND path = ?""",
            (self._scope, ref, path),
        ).fetchone()
        return SkillSelection.model_validate(self._decode(row)) if row is not None else None

    def for_ref(self, ref: BranchRef) -> dict[str, SkillSelection]:
        rows = self._connection.execute(
            """SELECT project_id, ref, path, enabled, version, content_hash, actor, decided_at
               FROM project_skill_selections WHERE project_id = ? AND ref = ? ORDER BY path""",
            (self._scope, ref),
        )
        return {row["path"]: SkillSelection.model_validate(self._decode(row)) for row in rows}

    def save(self, selection: SkillSelection, *, expected_version: int) -> SkillSelection:
        """Advance the selection by one version only if the expected version still holds."""
        # Deferred: repositories imports this module while defining UnitOfWork, so the
        # shared exception is not bound until that module has finished importing.
        from .repositories import WriteConflict

        if str(selection.project_id) != self._scope:
            raise ValueError("Selection is outside the transaction scope")
        if selection.version != expected_version + 1 or expected_version < 0:
            raise ValueError("A selection update must advance its version by one")
        existing = self.get(selection.ref, selection.path)
        if existing is None and expected_version != 0:
            raise WriteConflict("Skill selection version changed")
        fields = selection.model_dump(mode="json")
        fields["enabled"] = int(selection.enabled)
        cursor = self._connection.execute(
            """INSERT INTO project_skill_selections
                   (project_id, ref, path, enabled, version, content_hash, actor, decided_at)
               VALUES (:project_id, :ref, :path, :enabled, :version, :content_hash, :actor, :decided_at)
               ON CONFLICT (project_id, ref, path) DO UPDATE SET
                   enabled = excluded.enabled, version = excluded.version,
                   content_hash = excluded.content_hash, actor = excluded.actor,
                   decided_at = excluded.decided_at
               WHERE project_skill_selections.version = :expected_version""",
            {**fields, "expected_version": expected_version},
        )
        if cursor.rowcount != 1:
            raise WriteConflict("Skill selection version changed")
        return selection

    @staticmethod
    def _decode(row: sqlite3.Row) -> dict:
        fields = dict(row)
        fields["enabled"] = bool(fields["enabled"])
        return fields


    def sources(self) -> tuple[dict, ...]:
        rows = self._connection.execute(
            "SELECT * FROM skill_sources WHERE project_id = ? ORDER BY location, id", (self._scope,),
        )
        return tuple(dict(row) for row in rows)

    def add_source(self, fields: dict) -> None:
        from .repositories import WriteConflict

        if len(self.sources()) >= 8:
            raise WriteConflict("A project can register up to eight external skill sources")
        try:
            self._connection.execute(
                """INSERT INTO skill_sources (project_id,id,kind,location,branch,subfolder,revision,manifest,version)
                   VALUES (:project_id,:id,:kind,:location,:branch,:subfolder,:revision,:manifest,1)""",
                {**fields, "project_id": self._scope},
            )
        except sqlite3.IntegrityError:
            raise WriteConflict("This skill source is already registered") from None

    def refresh_source(self, source_id: str, revision: str, manifest: str, version: int) -> None:
        from .repositories import WriteConflict

        cursor = self._connection.execute(
            """UPDATE skill_sources SET revision=?, manifest=?, version=version+1
               WHERE project_id=? AND id=? AND version=?""",
            (revision, manifest, self._scope, source_id, version),
        )
        if cursor.rowcount != 1:
            raise WriteConflict("The source changed during refresh")

    def remove_source(self, source_id: str, version: int) -> None:
        from .repositories import WriteConflict

        cursor = self._connection.execute(
            "DELETE FROM skill_sources WHERE project_id=? AND id=? AND version=?",
            (self._scope, source_id, version),
        )
        if cursor.rowcount != 1:
            raise WriteConflict("The source changed before removal")
        self._connection.execute(
            "DELETE FROM project_skill_selections WHERE project_id=? AND path GLOB ?",
            (self._scope, f"@skill-sources/{source_id}/*"),
        )
