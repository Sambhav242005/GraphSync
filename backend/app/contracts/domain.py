"""Shared persisted and wire types for the v1 API."""

from datetime import datetime, timezone
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, JsonValue, model_validator


def repository_path(value: str) -> str:
    if any(part in {"", ".", ".."} for part in value.split("/")) or any(
        char in value for char in ("\\", ":", "\x00")
    ):
        raise ValueError("Expected a normalized repository-relative path")
    return value


def branch_ref(value: str) -> str:
    parts = value.removeprefix("refs/heads/").split("/")
    if any(not part or part.startswith(".") or part.endswith(".lock") for part in parts) or (
        value.endswith(".") or ".." in value or "@{" in value
        or any(ord(char) <= 32 or ord(char) == 127 or char in "~^:?*[\\" for char in value)
    ):
        raise ValueError("Expected a fully qualified Git branch ref")
    return value


UtcTimestamp = Annotated[AwareDatetime, AfterValidator(lambda value: value.astimezone(timezone.utc))]
CommitSha = Annotated[str, Field(pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")]
ContentHash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
BranchRef = Annotated[str, Field(pattern=r"^refs/heads/.+$"), AfterValidator(branch_ref)]
RepoPath = Annotated[str, Field(min_length=1), AfterValidator(repository_path)]
Positive = Annotated[int, Field(ge=1, strict=True)]
Nonnegative = Annotated[int, Field(ge=0, strict=True)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Stage(StrEnum):
    IDENTIFY = "identify"
    BUILD = "build"
    TEST = "test"
    OPTIMIZE = "optimize"
    DONE = "done"


class ExecutionState(StrEnum):
    QUEUED = "queued"
    READY = "ready"
    RUNNING = "running"
    BLOCKED = "blocked"
    FAILED = "failed"
    PAUSED = "paused"
    COMPLETED = "completed"
    CANCELED = "canceled"


class IntegrationState(StrEnum):
    PENDING = "pending"
    PROPOSED = "proposed"
    CHECKING = "checking"
    BLOCKED = "blocked"
    VERIFIED = "verified"
    MERGED = "merged"


class Snapshot(Contract):
    id: UUID
    project_id: UUID
    ref: BranchRef
    commit_sha: CommitSha
    worktree_id: UUID | None = None
    overlay_hash: ContentHash | None = None
    overlay_generation: Positive | None = None
    graph_revision: Nonnegative = 0
    state: Literal["pending", "partial", "ready", "unavailable"] = "pending"

    @model_validator(mode="after")
    def validate_overlay(self) -> Self:
        if (self.overlay_hash is None) != (self.overlay_generation is None):
            raise ValueError("Overlay hash and generation must be supplied together")
        if self.overlay_hash is not None and self.worktree_id is None:
            raise ValueError("An overlay requires a worktree identity")
        return self


class Project(Contract):
    id: UUID
    repo_root: str
    integration_ref: BranchRef
    goal: str
    policy_version: Positive


Harness = Literal["ollama", "codex", "opencode"]


class Task(Contract):
    harness: Harness = "ollama"
    id: UUID
    project_id: UUID
    run_id: UUID | None = None
    title: Annotated[str, Field(min_length=1, max_length=200)]
    acceptance: Annotated[tuple[str, ...], Field(min_length=1)]
    target_ref: BranchRef
    planned_paths: tuple[RepoPath, ...] = ()
    dependency_ids: tuple[UUID, ...] = ()
    owner_id: UUID | None = None
    stage: Stage = Stage.IDENTIFY
    execution_state: ExecutionState = ExecutionState.QUEUED
    integration_state: IntegrationState = IntegrationState.PENDING
    version: Positive = 1
    blocker: str | None = None


class SourceSpan(Contract):
    path: RepoPath
    start_line: Positive
    end_line: Positive
    symbol: str | None = None

    @model_validator(mode="after")
    def validate_order(self) -> Self:
        if self.end_line < self.start_line:
            raise ValueError("Source end line precedes its start line")
        return self


class Evidence(Contract):
    id: UUID
    project_id: UUID
    snapshot_id: UUID
    kind: Literal["source", "note", "decision", "log", "artifact"]
    content_hash: ContentHash
    span: SourceSpan | None = None
    source_id: UUID | None = None

    @model_validator(mode="after")
    def validate_origin(self) -> Self:
        if self.kind == "source" and self.span is None:
            raise ValueError("Source evidence requires a span")
        if self.kind != "source" and self.source_id is None:
            raise ValueError("Evidence requires its original record identity")
        return self


class GraphLayer(StrEnum):
    STRUCTURAL = "structural"
    SEMANTIC = "semantic"
    INTENTIONAL = "intentional"
    OPERATIONAL = "operational"


class FactStatus(StrEnum):
    PROPOSED = "proposed"
    OBSERVED = "observed"
    VERIFIED = "verified"
    DISPUTED = "disputed"
    SUPERSEDED = "superseded"
    RETRACTED = "retracted"


class GraphRecord(Contract):
    id: UUID
    project_id: UUID
    snapshot_id: UUID | None = None
    approved_decision_id: UUID | None = None
    layer: GraphLayer
    subject_id: UUID
    predicate: str
    value: JsonValue
    evidence_ids: Annotated[tuple[UUID, ...], Field(min_length=1)]
    status: FactStatus
    revision: Positive
    supersedes_id: UUID | None = None

    @model_validator(mode="after")
    def validate_scope(self) -> Self:
        if self.snapshot_id is None and (self.layer != GraphLayer.INTENTIONAL or self.approved_decision_id is None):
            raise ValueError("Project-wide records require an approved intentional decision")
        return self


class Usage(Contract):
    call_id: UUID
    provider: str
    model: str
    category: str
    count_source: Literal["provider", "estimate", "unknown"]
    input_tokens: Nonnegative | None = None
    output_tokens: Nonnegative | None = None
    cached_input_tokens: Nonnegative | None = None
    duration_ms: Nonnegative

    @model_validator(mode="after")
    def validate_counts(self) -> Self:
        counts = (self.input_tokens, self.output_tokens, self.cached_input_tokens)
        if (self.count_source == "unknown") != all(count is None for count in counts):
            raise ValueError("Token counts require a known count source")
        if self.cached_input_tokens is not None and (
            self.input_tokens is None or self.cached_input_tokens > self.input_tokens
        ):
            raise ValueError("Cached tokens must be a subset of input tokens")
        return self


EventKind = Literal[
    "task.changed", "agent.state.changed", "branch.head.changed", "worktree.overlay.changed",
    "reservation.changed", "merge.candidate.changed", "merge.published", "note.created",
    "graph.index.changed", "knowledge.fact.changed", "knowledge.extraction.failed",
    "semantic.invalidated", "context.invalidated", "context.delivered", "context.ack",
    "capability.selected", "capability.granted", "capability.denied", "capability.revoked",
    "tool.invoked", "clarification.created", "clarification.answered", "verification.completed",
    "usage.recorded", "integration.health.changed",
]


class Event(Contract):
    seq: Positive
    project_id: UUID
    run_id: UUID | None = None
    kind: EventKind
    ref: BranchRef | None = None
    snapshot_id: UUID | None = None
    graph_revision: Nonnegative | None = None
    actor_id: UUID | None = None
    payload: dict[str, JsonValue]
    timestamp: UtcTimestamp


class ApiError(Contract):
    code: str
    message: str
    details: dict[str, JsonValue] | None = None
    retryable: bool = False


class Health(Contract):
    status: Literal["ok"] = "ok"
    api_version: Literal["v1"] = "v1"
