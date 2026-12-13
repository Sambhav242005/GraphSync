"""Typed structural observations for indexing and graph publication."""

from dataclasses import dataclass
from typing import Literal

from ..contracts.domain import CommitSha, ContentHash, Contract, Nonnegative, RepoPath, Snapshot, SourceSpan
from ..contracts.ports import IndexResult

RecordKind = Literal["definition", "import", "export", "call", "render", "route", "test"]
Language = Literal["python", "javascript", "typescript", "tsx"]


class StructuralRecord(Contract):
    kind: RecordKind
    name: str
    span: SourceSpan
    start_column_utf8: Nonnegative
    end_column_utf8: Nonnegative
    container: str | None = None
    target: str | None = None
    inputs: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()
    failures: tuple[str, ...] = ()
    resolution: Literal["observed", "heuristic", "unresolved"] = "observed"


class IndexedFile(Contract):
    path: RepoPath
    git_oid: CommitSha
    size_bytes: Nonnegative | None = None
    content_hash: ContentHash | None = None
    language: Language | None = None
    parser_version: str | None = None
    state: Literal["indexed", "unsupported", "unavailable", "parse_error", "file_limit", "record_limit"]
    records: tuple[StructuralRecord, ...] = ()


class StructuralIndex(IndexResult):
    snapshot: Snapshot
    files: tuple[IndexedFile, ...]
    omitted_paths: Nonnegative = 0
    excluded_paths: Nonnegative = 0
    invalid_paths: Nonnegative = 0


class SourceHistory(Contract):
    snapshot: Snapshot
    path: RepoPath
    commits: tuple[CommitSha, ...]
    truncated: bool
    shallow: bool


@dataclass(frozen=True)
class IndexLimits:
    max_tree_bytes: int = 4 * 1024 * 1024
    max_files: int = 512
    max_file_bytes: int = 256 * 1024
    max_total_bytes: int = 8 * 1024 * 1024
    max_records_per_file: int = 1000

    def __post_init__(self) -> None:
        if min(self.max_tree_bytes, self.max_files, self.max_file_bytes,
               self.max_total_bytes, self.max_records_per_file) < 1:
            raise ValueError("Structural index limits must be positive")
