"""Explicitly approved publication of a reviewed source edit."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from app.api.projects import authenticate
from app.contracts.domain import ApiError
from app.knowledge.edit_branch import GraphEditBranchService, GraphEditCommitRequest, GraphEditCommitResult

router = APIRouter(
    prefix="/api/v1/projects", tags=["knowledge"], dependencies=[Depends(authenticate)],
    responses={status: {"model": ApiError} for status in (401, 403, 404, 409, 413, 422, 503)},
)


def _service(request: Request) -> GraphEditBranchService:
    return GraphEditBranchService(request.app.state.database, request.app.state.graph_service)


@router.post(
    "/{project_id}/knowledge/graph/edits/commit", status_code=201,
    responses={200: {"model": GraphEditCommitResult}},
)
def commit_graph_edit(
    project_id: UUID, request: GraphEditCommitRequest, response: Response,
    service: Annotated[GraphEditBranchService, Depends(_service)],
) -> GraphEditCommitResult:
    result = service.commit(project_id, request)
    if not result.created:
        response.status_code = 200
    return result
