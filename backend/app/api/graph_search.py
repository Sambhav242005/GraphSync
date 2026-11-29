"""Authenticated, snapshot-scoped graph search."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from app.api.projects import authenticate
from app.contracts.domain import ApiError
from app.knowledge.search import GraphSearchRequest, GraphSearchService, GraphSearchView

router = APIRouter(
    prefix="/api/v1/projects", tags=["knowledge"], dependencies=[Depends(authenticate)],
    responses={status: {"model": ApiError} for status in (401, 403, 404, 409, 422, 503)},
)


def _service(request: Request) -> GraphSearchService:
    return request.app.state.graph_search


@router.post("/{project_id}/knowledge/graph/search")
def search_graph(
    project_id: UUID, request: GraphSearchRequest, service: Annotated[GraphSearchService, Depends(_service)],
) -> GraphSearchView:
    return service.search(project_id, request)
