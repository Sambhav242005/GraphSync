"""Public wire types shared by the operator UI and revision-bound MCP clients."""

from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from app.capabilities.policy import ScopedPath
from app.contracts.domain import CommitSha, ContentHash, Contract, Nonnegative, Positive, Snapshot
from .graph_types import IndexGraphRequest

Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
Source = Literal["code", "git", "tasks", "skills", "semantic"]


class AskRequest(IndexGraphRequest):
    question: Question
    focus_path: ScopedPath | None = None
    history_commit: CommitSha | None = None
    overlay_generation: Positive | None = None
    overlay_hash: ContentHash | None = None

    @model_validator(mode="after")
    def revision(self) -> Self:
        if (self.overlay_generation is None) != (self.overlay_hash is None):
            raise ValueError("An overlay requires both its content hash and generation")
        if self.overlay_hash and self.history_commit and self.history_commit != self.commit_sha:
            raise ValueError("Live worktree evidence requires its own base commit")
        return self


class AnswerEvidence(Contract):
    id: str
    source: Source
    title: str
    text: str
    path: str | None = None
    line: Positive | None = None


class TraceStep(Contract):
    step: str
    kind: Literal["model", "tool"]
    model: str | None = None
    status: Literal["ok", "failed", "fallback", "empty"]
    duration_ms: Nonnegative
    input_tokens: Nonnegative | None = None
    output_tokens: Nonnegative | None = None


class KnowledgeAnswer(Contract):
    scope: Snapshot
    history_commit: CommitSha | None = None
    overlay_hash: ContentHash | None = None
    overlay_generation: Positive | None = None
    mode: Literal["baseline", "routed"]
    answer: str
    evidence: tuple[AnswerEvidence, ...]
    unresolved: bool
    trace: tuple[TraceStep, ...]
    elapsed_ms: Nonnegative
    cache_state: str


class KnowledgeComparison(Contract):
    scope: Snapshot
    baseline: KnowledgeAnswer
    routed: KnowledgeAnswer
