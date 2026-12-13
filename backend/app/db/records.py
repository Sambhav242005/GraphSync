"""Storage records whose public API belongs to later services."""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, JsonValue, model_validator

from app.contracts.domain import (
    BranchRef, CommitSha, ContentHash, Contract, ExecutionState, Positive, RepoPath, UtcTimestamp,
)


class Run(Contract):
    id: UUID
    project_id: UUID
    state: ExecutionState = ExecutionState.QUEUED
    budgets: dict[str, JsonValue] = Field(default_factory=dict)
    created_at: UtcTimestamp
    finished_at: UtcTimestamp | None = None

    @model_validator(mode="after")
    def validate_timestamps(self) -> Self:
        if self.finished_at is not None and self.finished_at < self.created_at:
            raise ValueError("Run finished before its creation")
        return self


class LocalOutput(Contract):
    project_id: UUID
    attempt_id: UUID
    snapshot_id: UUID


class LocalCandidate(Contract):
    project_id: UUID
    attempt_id: UUID
    candidate_id: UUID
    task_version: Positive


class LocalProposal(Contract):
    project_id: UUID
    attempt_id: UUID
    task_id: UUID
    snapshot_id: UUID
    evidence_id: UUID
    source_id: UUID
    content_hash: ContentHash
    preview_hash: ContentHash
    replacement: Annotated[str, Field(min_length=1, max_length=524288, repr=False)]
    test_path: RepoPath


class Attempt(Contract):
    id: UUID
    project_id: UUID
    task_id: UUID
    run_id: UUID | None = None
    snapshot_id: UUID
    agent_id: UUID | None = None
    session_id: str | None = None
    worktree_id: UUID | None = None
    state: ExecutionState | Literal["unknown"] = ExecutionState.QUEUED
    provider: str | None = None
    model: str | None = None
    context_manifest_id: UUID | None = None
    created_at: UtcTimestamp
    finished_at: UtcTimestamp | None = None

    @model_validator(mode="after")
    def validate_timestamps(self) -> Self:
        if self.finished_at is not None and self.finished_at < self.created_at:
            raise ValueError("Attempt finished before its creation")
        return self


class Ref(Contract):
    project_id: UUID
    full_ref: BranchRef
    observed_head_sha: CommitSha | None = None
    state: Literal["active", "deleted", "unavailable"]
    observed_at: UtcTimestamp

    @model_validator(mode="after")
    def validate_head(self) -> Self:
        if (self.state == "active") != (self.observed_head_sha is not None):
            raise ValueError("An active ref requires its current head SHA")
        return self


class Entity(Contract):
    id: UUID
    project_id: UUID
    kind: Annotated[str, Field(min_length=1)]
    canonical_key: Annotated[str, Field(min_length=1)]


class Policy(Contract):
    project_id: UUID
    version: Positive
    rules: tuple[dict[str, JsonValue], ...]
    limits: dict[str, JsonValue] = Field(default_factory=dict)
    approval_id: UUID | None = None
    created_at: UtcTimestamp
