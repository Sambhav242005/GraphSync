"""Branch history and semantic projection wire contracts."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from app.contracts.domain import BranchRef, CommitSha, ContentHash, Contract, RepoPath
from app.projects.models import BranchHead


class CommitEntry(Contract):
    sha: CommitSha
    parents: tuple[CommitSha, ...]
    subject: str
    author: str
    timestamp: str
    refs: tuple[BranchRef, ...]


class OverlayEntry(Contract):
    base_sha: CommitSha
    generation: int
    content_hash: ContentHash
    paths: tuple[RepoPath, ...]
    task_id: UUID | None
    attempt_id: UUID | None
    worktree_id: UUID
    truncated: bool = False


class TimelineView(Contract):
    ref: BranchRef
    head: CommitSha
    branches: tuple[BranchHead, ...]
    commits: tuple[CommitEntry, ...]
    overlay: OverlayEntry | None
    truncated: bool


class MapItem(Contract):
    id: str
    kind: Literal["feature", "code", "edge"]
    name: str
    description: str
    path: RepoPath
    start_line: int
    end_line: int
    excerpt: str
    content_hash: ContentHash
    source: str | None = None
    target: str | None = None
    relation: str | None = None
    status: Literal["observed", "inferred", "reviewed", "disputed"] = "observed"
    model: str | None = None
    version: int = 1


class MapView(Contract):
    ref: BranchRef
    commit: CommitSha
    overlay: ContentHash | None = None
    generation: int = 0
    state: Literal["pending", "ready", "partial", "failed"]
    items: tuple[MapItem, ...] = ()
    truncated: bool = False
    error: str | None = None
    extractor_version: str = "semantic-1"


class MapScope(Contract):
    ref: BranchRef
    commit: CommitSha
    overlay: ContentHash | None = None


class ReviewMapItem(MapScope):
    id: Annotated[str, Field(max_length=80)]
    expected_version: Annotated[int, Field(ge=1)]
    status: Literal["reviewed", "disputed"]
    description: Annotated[str, Field(min_length=1, max_length=600)] | None = None


class MapHistoryEntry(Contract):
    commit: CommitSha
    overlay: ContentHash | None
    item: MapItem


class MapHistoryView(Contract):
    entries: tuple[MapHistoryEntry, ...]


class MapDelta(Contract):
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()


class ChangeDetail(Contract):
    ref: BranchRef
    commit: CommitSha
    parent: CommitSha | None
    paths: tuple[RepoPath, ...]
    patch: str
    truncated: bool
    task_id: UUID | None = None
    attempt_id: UUID | None = None
    model: str | None = None
    delta: MapDelta
    compared: bool

