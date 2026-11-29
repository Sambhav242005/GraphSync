"""Wire records for the structural graph at one committed branch snapshot."""

from typing import Literal
from uuid import UUID

from app.contracts.domain import BranchRef, CommitSha, Contract, Evidence, Nonnegative, RepoPath, Snapshot

NodeKind = Literal["file", "definition", "route", "test"]
EdgeKind = Literal["contains", "import", "export", "call", "render", "route", "test"]
Resolution = Literal["observed", "heuristic", "unresolved"]


class SourceColumns(Contract):
    start_utf8: Nonnegative
    end_utf8: Nonnegative


class GraphNode(Contract):
    id: UUID
    kind: NodeKind
    name: str
    path: RepoPath
    evidence: Evidence | None
    columns: SourceColumns | None


class GraphEdge(Contract):
    source_id: UUID
    target_id: UUID | None
    kind: EdgeKind
    name: str
    resolution: Resolution
    evidence: Evidence
    columns: SourceColumns | None


class GraphView(Contract):
    scope: Snapshot
    nodes: tuple[GraphNode, ...]
    edges: tuple[GraphEdge, ...]
    truncated: bool


class IndexGraphRequest(Contract):
    snapshot_id: UUID
    ref: BranchRef
    commit_sha: CommitSha
