"""The only supported gateway handler reads small regular Git blobs."""

from hashlib import sha256
import json
from pathlib import Path
from typing import Annotated

from pydantic import Field

from app.contracts.domain import CommitSha, Contract
from app.contracts.ports import CapabilityMeta
from app.ingestion.git_source import GitSource

from .policy import ScopedPath


class ReadSourceArgs(Contract):
    path: ScopedPath
    max_bytes: Annotated[int, Field(strict=True, ge=1, le=65_536)] | None = None


class SourceResult(Contract):
    path: ScopedPath
    commit_sha: CommitSha
    text: str


READ_SOURCE = CapabilityMeta(
    id="read-source", kind="native", version="1",
    purpose="Read a bounded regular text file at the assigned committed snapshot.",
    schema_hash=sha256(json.dumps(ReadSourceArgs.model_json_schema(), sort_keys=True).encode()).hexdigest(),
    scopes=("snapshot:read",), side_effect="read",
)


class SourceError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def read_source(repo_root: str, commit_sha: str, path: str, max_bytes: int) -> SourceResult:
    source = GitSource(Path(repo_root))
    entries = source.tree(commit_sha, (path,), max_bytes=8_192)
    exact = [entry for entry in entries if entry.path == path.encode("utf-8")]
    if len(exact) != 1:
        raise SourceError("source_not_found")
    entry = exact[0]
    if entry.mode not in {b"100644", b"100755"} or entry.size is None:
        raise SourceError("source_type_denied")
    if entry.size > max_bytes:
        raise SourceError("source_limit_exceeded")
    try:
        text = source.blobs((entry,))[entry.oid].decode("utf-8")
    except UnicodeDecodeError as error:
        raise SourceError("source_encoding_unsupported") from error
    if "\x00" in text:
        raise SourceError("source_encoding_unsupported")
    return SourceResult(path=path, commit_sha=commit_sha, text=text)
