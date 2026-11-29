"""Typed inputs and stored evidence for append-only knowledge intake."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StrictBytes, StrictStr

from ..contracts.domain import BranchRef, ContentHash, Contract, Evidence, Nonnegative, Positive, UtcTimestamp

MAX_CONTENT_BYTES = 65_536
EXTRACTION_SCHEMA_VERSION = 1
MAX_EXTRACTION_ATTEMPTS = 3

KnowledgeKind = Literal["note", "log", "decision"]
KnowledgeStatus = Literal["proposed", "observed"]
ContentFormat = Literal["utf-8", "bytes"]
JobState = Literal["pending", "running", "completed", "failed"]
SourceKey = Annotated[str, Field(min_length=1, max_length=128)]


class KnowledgeSubmission(Contract):
    snapshot_id: UUID
    ref: BranchRef
    kind: KnowledgeKind
    content: Annotated[StrictStr | StrictBytes, Field(repr=False, exclude=True)]
    task_id: UUID | None = None
    attempt_id: UUID | None = None
    source_key: SourceKey | None = None


class NoteOriginal(Contract):
    id: UUID
    project_id: UUID
    snapshot_id: UUID
    evidence_id: UUID
    kind: KnowledgeKind
    status: KnowledgeStatus
    content: Annotated[StrictBytes, Field(repr=False, exclude=True)]
    content_format: ContentFormat
    content_hash: ContentHash
    actor_id: UUID | None = None
    task_id: UUID | None = None
    attempt_id: UUID | None = None
    source_key: SourceKey | None = None
    created_at: UtcTimestamp

    def text(self) -> str | None:
        """Return text only for an original stored with UTF-8 encoding."""
        return self.content.decode("utf-8") if self.content_format == "utf-8" else None


class ExtractionJob(Contract):
    id: UUID
    project_id: UUID
    snapshot_id: UUID
    note_id: UUID
    schema_version: Positive
    state: JobState = "pending"
    attempts: Nonnegative = 0
    lease_id: UUID | None = None
    lease_expires_at: UtcTimestamp | None = None
    created_at: UtcTimestamp
    updated_at: UtcTimestamp


class IntakeResult(Contract):
    original: NoteOriginal
    evidence: Evidence
    extraction: ExtractionJob
    created: bool
    event_seq: Positive | None = None
