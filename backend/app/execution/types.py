"""Typed records for the execution runtime.

These are wire types: frozen, strict and safe to publish through ``contract_openapi``.
Raw process output is never stored here; only hashes and bounded previews are.
"""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from app.contracts.domain import (
    BranchRef,
    CommitSha,
    ContentHash,
    Contract,
    ExecutionState,
    IntegrationState,
    Nonnegative,
    Positive,
    RepoPath,
    Stage,
    UtcTimestamp,
)
from app.contracts.ports import CommandResult, Usage, VerificationResult
from app.db.merge_candidates import CandidateState

CapabilityId = Annotated[str, Field(min_length=1, max_length=100)]
Role = Annotated[str, Field(min_length=1, max_length=64)]
CheckId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
OutputPreview = Annotated[str, Field(max_length=4096)]


class ProviderCapabilities(Contract):
    """Observed support only; absence of evidence is reported as unknown."""

    provider: str
    version: str | None = None
    supported: bool = False
    supports_session_resume: bool | Literal["unknown"] = "unknown"
    supports_cancel: bool | Literal["unknown"] = "unknown"
    supports_context_delivery: bool | Literal["unknown"] = "unknown"
    supports_capability_refresh: bool | Literal["unknown"] = "unknown"
    usage_count_source: Literal["provider", "estimate", "unknown"] = "unknown"
    probed_at: UtcTimestamp
    reason: str | None = None


class WorkerInvocation(Contract):
    """Caller-independent inputs for one bounded worker call."""

    task_id: UUID
    attempt_id: UUID
    worktree_id: UUID
    prompt: Annotated[str, Field(min_length=1, max_length=8000)]
    timeout_seconds: Positive
    max_output_tokens: Positive = 4096


class DispatchRequest(Contract):
    task_id: UUID
    expected_version: Positive
    base_sha: CommitSha
    ref: BranchRef
    role: Role
    allowed_paths: tuple[RepoPath, ...]
    timeout_seconds: Positive = 900


class DispatchDecision(Contract):
    task_id: UUID
    attempt_id: UUID
    snapshot_id: UUID
    base_snapshot_id: UUID
    ref: BranchRef
    commit_sha: CommitSha
    session_id: str
    provider: str
    capability_ids: tuple[CapabilityId, ...]
    granted_paths: tuple[RepoPath, ...]
    capabilities: ProviderCapabilities


class CheckRequest(Contract):
    task_id: UUID
    check_id: CheckId
    expected_snapshot_id: UUID
    expected_commit_sha: CommitSha
    timeout_seconds: Positive = 300


class CheckExecution(Contract):
    task_id: UUID
    check_id: CheckId
    result: CommandResult
    snapshot_id: UUID
    ref: BranchRef
    commit_sha: CommitSha
    worktree_id: UUID
    output_sha256: ContentHash
    output_bytes: Nonnegative
    truncated: bool
    output_preview: OutputPreview
    raw_available: bool = True


class PreviewDecision(Contract):
    task_id: UUID
    snapshot_id: UUID
    ref: BranchRef
    commit_sha: CommitSha
    expected_target_sha: CommitSha | None = None
    branch_local_completed: bool
    execution_state: ExecutionState
    integration_state: IntegrationState
    verified: bool
    can_integrate: bool
    reason: str | None = None


class PreviewRequest(Contract):
    snapshot_id: UUID
    commit_sha: CommitSha
    ref: BranchRef


class PrepareMergeRequest(Contract):
    expected_version: Positive
    source_snapshot_id: UUID
    expected_target_sha: CommitSha


class CandidateChecksRequest(Contract):
    candidate_id: UUID
    expected_version: Positive
    report: VerificationResult


class RepairRequest(Contract):
    expected_version: Positive
    reason: Annotated[str, Field(min_length=1, max_length=300)] = "checks_failed"


class MergeApprovalRequest(Contract):
    id: UUID
    source_sha: CommitSha
    candidate_sha: CommitSha


class MergeDecisionRequest(Contract):
    expected_version: Positive
    action: Literal["approve", "publish"]
    approval: MergeApprovalRequest
    expected_target_sha: CommitSha


class MergeDecision(Contract):
    candidate_id: UUID
    state: CandidateState
    expected_target_sha: CommitSha
    current_target_sha: CommitSha | None
    verified: bool
    integrated: bool
    reason: str | None = None


class RepairDecision(Contract):
    task_id: UUID
    attempt_id: UUID | None
    attempt_number: Nonnegative
    state: ExecutionState
    stage: Stage
    reason: str


class ExecutionStatus(Contract):
    task_id: UUID
    run_id: UUID | None = None
    title: str
    stage: Stage
    execution_state: ExecutionState
    integration_state: IntegrationState
    version: Positive
    ref: BranchRef
    snapshot_id: UUID | None = None
    commit_sha: CommitSha | None = None
    attempt_id: UUID | None = None
    attempt_state: str | None = None
    session_id: str | None = None
    provider: str | None = None
    usage: tuple[Usage, ...] = ()
    check_count: Nonnegative = 0
    last_verification_passed: bool | None = None


class ExecutionStatusView(Contract):
    project_id: UUID
    tasks: tuple[ExecutionStatus, ...]
