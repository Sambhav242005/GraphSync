"""Public chatbot wire types and the injected tool-executor port."""

from typing import Annotated, Literal, Protocol
from uuid import UUID

from pydantic import Field, JsonValue

from app.contracts.domain import BranchRef, CommitSha, Contract, Nonnegative, Snapshot

ChatRole = Literal["user", "assistant"]
ToolStatus = Literal["ok", "empty", "denied", "failed"]
StoppedReason = Literal["answer", "tool_limit", "unavailable", "scope_denied"]


class ChatMessage(Contract):
    role: ChatRole
    content: Annotated[str, Field(min_length=1, max_length=8_000)]


class ChatUsage(Contract):
    input_tokens: Nonnegative | None = None
    output_tokens: Nonnegative | None = None
    model: Annotated[str, Field(min_length=1, max_length=128)]


class ChatRequest(Contract):
    snapshot_id: UUID
    ref: BranchRef
    commit_sha: CommitSha
    messages: Annotated[tuple[ChatMessage, ...], Field(min_length=1, max_length=20)]
    max_rounds: Annotated[int, Field(ge=1, le=4, strict=True)] = 3


class ChatToolCall(Contract):
    id: Annotated[str, Field(min_length=1, max_length=128)]
    name: Annotated[str, Field(min_length=1, max_length=128)]
    arguments: dict[str, JsonValue]
    status: ToolStatus
    summary: Annotated[str, Field(max_length=400)] = ""


class ChatReply(Contract):
    answer: Annotated[str, Field(max_length=32_000)]
    tool_calls: tuple[ChatToolCall, ...]
    scope: Snapshot
    stopped_reason: StoppedReason
    usage: ChatUsage


class ToolOutcome(Contract):
    """Result of one allowlisted in-process tool call (no HTTP, shell or writes)."""

    status: Literal["ok", "empty", "failed"] = "ok"
    summary: Annotated[str, Field(max_length=400)] = ""


class ToolScopeDenied(ValueError):
    """The executor refused a call because it is outside the caller's exact scope."""


class ToolExecutor(Protocol):
    def __call__(self, name: str, arguments: dict[str, JsonValue], scope: Snapshot) -> ToolOutcome: ...
