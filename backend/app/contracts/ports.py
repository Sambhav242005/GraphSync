"""Dependencies implemented by factory modules and external adapters."""

from collections.abc import AsyncIterator
from typing import Annotated, Literal, Protocol
from uuid import UUID

from pydantic import Field, JsonValue

from .domain import (
    ContentHash, Contract, Evidence, Nonnegative, Positive, RepoPath, Snapshot, SourceSpan,
    Usage, UtcTimestamp,
)

CapabilityId = Annotated[str, Field(min_length=1, max_length=100)]


class ModelLimits(Contract):
    max_input_bytes: Positive
    max_output_tokens: Positive
    max_requests: Nonnegative


class DecisionRequest(Contract):
    purpose: str
    context: str
    candidate_ids: Annotated[tuple[str, ...], Field(min_length=1, max_length=100)]
    max_selected: Positive
    limits: ModelLimits


class DecisionResult(Contract):
    selected_ids: tuple[str, ...]
    reason_code: str
    mode: Literal["model", "fallback", "abstained"]
    model_version: str | None = None
    duration_ms: Nonnegative


class ExtractionRequest(Contract):
    snapshot: Snapshot
    evidence: Evidence
    excerpt: str
    allowed_predicates: tuple[str, ...]
    limits: ModelLimits


class FactCandidate(Contract):
    evidence_id: UUID
    predicate: str
    value: JsonValue
    excerpt_start: Nonnegative
    excerpt_end: Positive


class SynthesisRequest(Contract):
    snapshot: Snapshot
    feature: str
    evidence_ids: tuple[UUID, ...]
    excerpts: tuple[str, ...]
    limits: ModelLimits


class SemanticUnit(Contract):
    snapshot_id: UUID
    feature: str
    summary: str
    steps: tuple[str, ...]
    failure_paths: tuple[str, ...] = ()
    evidence_ids: Annotated[tuple[UUID, ...], Field(min_length=1)]
    model_version: str | None = None


class AttemptIdentity(Contract):
    """Claims constructed by the trusted gateway after authentication."""

    project_id: UUID
    task_id: UUID
    attempt_id: UUID
    snapshot_id: UUID


class TaskContext(Contract):
    identity: AttemptIdentity
    role: str
    summary: str
    allowed_paths: tuple[RepoPath, ...]


class CapabilityMeta(Contract):
    id: CapabilityId
    kind: Literal["native", "mcp", "skill"]
    version: str
    purpose: str
    schema_hash: ContentHash
    scopes: tuple[str, ...]
    side_effect: Literal["read", "write", "external"]


class Selection(Contract):
    capability_ids: tuple[CapabilityId, ...]
    reason_code: str


class Grant(Contract):
    id: UUID
    identity: AttemptIdentity
    capability_ids: tuple[CapabilityId, ...]
    allowed_paths: tuple[RepoPath, ...]
    argument_constraints: dict[str, JsonValue]
    policy_version: Positive
    expires_at: UtcTimestamp
    state: Literal["active", "revoked", "expired"]


class ToolRequest(Contract):
    request_id: UUID
    grant_id: UUID
    capability_id: CapabilityId
    arguments: dict[str, JsonValue]


class Authorization(Contract):
    allowed: bool
    reason_code: str


class Assignment(Contract):
    task: TaskContext
    snapshot: Snapshot
    worktree_id: UUID
    limits: ModelLimits


class ContextManifest(Contract):
    id: UUID
    identity: AttemptIdentity
    graph_revision: Nonnegative
    evidence_ids: tuple[UUID, ...]
    content_hash: ContentHash
    token_estimate: Nonnegative | None = None


class CapabilityManifest(Contract):
    grant: Grant
    content_hash: ContentHash


class SessionRef(Contract):
    provider: str
    session_id: str
    attempt_id: UUID


class DeliveryReceipt(Contract):
    state: Literal["pending", "delivered", "unsupported"]
    reason: str | None = None


class SessionEvent(Contract):
    kind: Literal["started", "output", "usage", "completed", "failed", "canceled", "unknown"]
    timestamp: UtcTimestamp
    message: str | None = None
    usage: Usage | None = None


class Command(Contract):
    argv: Annotated[tuple[str, ...], Field(min_length=1)]
    worktree_id: UUID
    timeout_seconds: Positive


class CommandResult(Contract):
    state: Literal["exited", "timed_out", "denied", "unavailable"]
    exit_code: int | None = None
    artifact_ids: tuple[UUID, ...] = ()


class IndexResult(Contract):
    snapshot_id: UUID
    spans: tuple[SourceSpan, ...]
    unsupported_paths: tuple[RepoPath, ...] = ()


class VerificationResult(Contract):
    snapshot_id: UUID
    checks: tuple[CommandResult, ...]


class DecisionModel(Protocol):
    def select(self, request: DecisionRequest) -> DecisionResult: ...


class ExtractionModel(Protocol):
    def extract(self, request: ExtractionRequest) -> tuple[FactCandidate, ...]: ...


class SynthesisModel(Protocol):
    def synthesize(self, request: SynthesisRequest) -> SemanticUnit: ...


class CapabilityRouter(Protocol):
    def recommend(self, task: TaskContext, candidates: tuple[CapabilityMeta, ...]) -> Selection: ...


class PolicyEngine(Protocol):
    def issue(self, selection: Selection, identity: AttemptIdentity) -> Grant: ...

    def authorize(self, request: ToolRequest, identity: AttemptIdentity) -> Authorization: ...


class AgentAdapter(Protocol):
    async def start(self, assignment: Assignment, context: ContextManifest, grant: CapabilityManifest) -> SessionRef: ...

    def events(self, session: SessionRef) -> AsyncIterator[SessionEvent]: ...

    async def cancel(self, session: SessionRef) -> None: ...

    async def deliver_context(self, session: SessionRef, context: ContextManifest) -> DeliveryReceipt: ...

    async def refresh_capabilities(self, session: SessionRef, grant: CapabilityManifest) -> DeliveryReceipt: ...


class SandboxRunner(Protocol):
    async def run(self, command: Command, identity: AttemptIdentity) -> CommandResult: ...


class Indexer(Protocol):
    def index(self, snapshot: Snapshot, paths: tuple[RepoPath, ...]) -> IndexResult: ...


class Verifier(Protocol):
    async def verify(self, snapshot: Snapshot, checks: tuple[Command, ...]) -> VerificationResult: ...
