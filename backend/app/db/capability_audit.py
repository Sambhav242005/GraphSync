"""Attempt credentials and redacted tool audit records."""

import sqlite3
from typing import Literal
from uuid import UUID

from app.contracts.domain import Contract, ContentHash, Nonnegative, UtcTimestamp


class TokenBinding(Contract):
    grant_id: UUID
    token_hash: ContentHash
    role: str
    provider: str


class ToolAudit(Contract):
    attempt_id: UUID
    request_id: UUID
    grant_id: UUID
    capability_id: str | None
    decision: Literal["allowed", "denied"]
    outcome: Literal["completed", "failed", "none"]
    reason_code: str
    argument_count: Nonnegative
    timestamp: UtcTimestamp


class CapabilityAudit:
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        self._connection = connection
        self._scope = str(project_id)

    def bind(self, binding: TokenBinding) -> None:
        self._connection.execute(
            """INSERT INTO capability_tokens(project_id, grant_id, token_hash, role, provider)
               VALUES (:project_id, :grant_id, :token_hash, :role, :provider)""",
            {"project_id": self._scope, **binding.model_dump(mode="json")},
        )

    def rotate(self, binding: TokenBinding) -> None:
        changed = self._connection.execute(
            """UPDATE capability_tokens SET token_hash=:token_hash
                WHERE project_id=:project_id AND grant_id=:grant_id AND provider=:provider AND role=:role""",
            {"project_id": self._scope, **binding.model_dump(mode="json")},
        )
        if changed.rowcount != 1:
            raise ValueError("No matching attempt binding")

    def binding(self, grant_id: UUID) -> TokenBinding | None:
        row = self._connection.execute(
            """SELECT grant_id, token_hash, role, provider FROM capability_tokens
               WHERE project_id = ? AND grant_id = ?""", (self._scope, str(grant_id)),
        ).fetchone()
        return TokenBinding.model_validate(dict(row)) if row is not None else None

    def seen(self, attempt_id: UUID, request_id: UUID) -> bool:
        return self._connection.execute(
            "SELECT 1 FROM tool_audit WHERE project_id=? AND attempt_id=? AND request_id=?",
            (self._scope, str(attempt_id), str(request_id)),
        ).fetchone() is not None

    def used(self, attempt_id: UUID) -> int:
        return self._connection.execute(
            "SELECT COUNT(*) FROM tool_audit WHERE project_id=? AND attempt_id=? AND decision='allowed'",
            (self._scope, str(attempt_id)),
        ).fetchone()[0]

    def add(self, entry: ToolAudit) -> None:
        self._connection.execute(
            """INSERT INTO tool_audit(project_id, attempt_id, request_id, grant_id, capability_id,
                                      decision, outcome, reason_code, argument_count, timestamp)
               VALUES (:project_id, :attempt_id, :request_id, :grant_id, :capability_id,
                       :decision, :outcome, :reason_code, :argument_count, :timestamp)""",
            {"project_id": self._scope, **entry.model_dump(mode="json")},
        )

    def for_attempt(self, attempt_id: UUID) -> tuple[ToolAudit, ...]:
        rows = self._connection.execute(
            """SELECT attempt_id, request_id, grant_id, capability_id, decision, outcome,
                      reason_code, argument_count, timestamp FROM tool_audit
               WHERE project_id=? AND attempt_id=? ORDER BY rowid""", (self._scope, str(attempt_id)),
        )
        return tuple(ToolAudit.model_validate(dict(row)) for row in rows)
