"""Authenticated intake of revision-anchored operator notes and logs."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field

from app.contracts.domain import ApiError, BranchRef, CommitSha, Contract
from app.knowledge.intake import KnowledgeIntake
from app.knowledge.types import IntakeResult, KnowledgeKind, KnowledgeSubmission, SourceKey
from app.projects.service import ProjectError

from .projects import authenticate


class NoteRequest(Contract):
    snapshot_id: UUID
    ref: BranchRef
    commit_sha: CommitSha
    kind: KnowledgeKind
    content: Annotated[str, Field(min_length=1, max_length=65_536, repr=False)]
    task_id: UUID | None = None
    attempt_id: UUID | None = None
    source_key: SourceKey | None = None


router = APIRouter(
    prefix="/api/v1/projects", tags=["evidence"], dependencies=[Depends(authenticate)],
    responses={status: {"model": ApiError} for status in (401, 403, 404, 409, 422, 503)},
)


@router.post("/{project_id}/notes", status_code=201, responses={200: {"model": IntakeResult}})
def ingest_note(project_id: UUID, note: NoteRequest, request: Request, response: Response) -> IntakeResult:
    database = request.app.state.database
    with database.read(project_id) as repos:
        snapshot = repos.snapshots.get(note.snapshot_id)
    if snapshot is None:
        snapshot = request.app.state.project_service.board(project_id, note.snapshot_id, note.ref, note.commit_sha).scope
        with database.transaction(project_id) as repos:
            if repos.snapshots.get(snapshot.id) is None:
                repos.snapshots.add(snapshot)
    if (snapshot.ref, snapshot.commit_sha) != (note.ref, note.commit_sha):
        raise ProjectError("snapshot_mismatch", "The note does not match the selected branch revision")
    submission = KnowledgeSubmission(**note.model_dump(exclude={"commit_sha"}))
    try:
        result = KnowledgeIntake(database, project_id).ingest(submission)
    except ValueError:
        raise ProjectError("invalid_evidence", "The evidence is invalid for the selected scope", status=422) from None
    if not result.created:
        response.status_code = 200
    return result
