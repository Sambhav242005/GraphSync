"""Persisted extraction candidates bound to immutable input evidence."""

from uuid import UUID

from ..cognition.extraction import ExtractionOutcome
from ..contracts.domain import ContentHash, Contract, Positive, UtcTimestamp
from .types import ExtractionJob


class StoredExtraction(Contract):
    job_id: UUID
    project_id: UUID
    snapshot_id: UUID
    note_id: UUID
    evidence_id: UUID
    schema_version: Positive
    content_hash: ContentHash
    outcome: ExtractionOutcome
    created_at: UtcTimestamp


class ExtractionRun(Contract):
    job: ExtractionJob
    result: StoredExtraction | None = None
