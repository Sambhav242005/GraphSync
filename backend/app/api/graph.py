"""Authenticated structural graph routes."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from app.api.projects import authenticate
from app.contracts.domain import ApiError, BranchRef, CommitSha
from app.knowledge.graph import GraphService
from app.knowledge.graph_types import GraphView, IndexGraphRequest

router = APIRouter(
    prefix="/api/v1/projects", tags=["knowledge"], dependencies=[Depends(authenticate)],
    responses={status: {"model": ApiError} for status in (401, 403, 404, 409, 422, 503)},
)


def _service(request: Request) -> GraphService:
    return request.app.state.graph_service


Service = Annotated[GraphService, Depends(_service)]


@router.get("/{project_id}/knowledge/graph")
def get_graph(
    project_id: UUID, service: Service, snapshot: Annotated[UUID, Query()],
    ref: Annotated[BranchRef, Query()], commit: Annotated[CommitSha, Query()],
) -> GraphView:
    return service.get(project_id, IndexGraphRequest(snapshot_id=snapshot, ref=ref, commit_sha=commit))


@router.post("/{project_id}/knowledge/graph/index")
def index_graph(project_id: UUID, request: IndexGraphRequest, service: Service) -> GraphView:
    return service.index(project_id, request)
