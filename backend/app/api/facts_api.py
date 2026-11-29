"""Authenticated routes for four-layer, revision-scoped graph facts."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from app.api.projects import authenticate
from app.contracts.domain import ApiError, BranchRef, CommitSha, ContentHash, Nonnegative
from app.knowledge.facts import (
    FactHistoryView, FactsService, FactsView, FactScope, GraphFact, ReviewFact,
)
from app.knowledge.incremental import InvalidateRequest, InvalidationView

router = APIRouter(
    prefix="/api/v1/projects", tags=["facts"], dependencies=[Depends(authenticate)],
    responses={status: {"model": ApiError} for status in (401, 403, 404, 409, 422, 503)},
)


def _service(request: Request) -> FactsService:
    service = getattr(request.app.state, "facts_service", None)
    if service is None:
        service = FactsService(request.app.state.database, request.app.state.project_service)
        request.app.state.facts_service = service
    return service


Service = Annotated[FactsService, Depends(_service)]


@router.get("/{project_id}/facts")
def get_facts(
    project_id: UUID, service: Service, ref: Annotated[BranchRef, Query()],
    commit: Annotated[CommitSha, Query()], overlay: Annotated[ContentHash | None, Query()] = None,
    generation: Annotated[Nonnegative | None, Query()] = None,
    snapshot: Annotated[UUID | None, Query()] = None,
) -> FactsView:
    scope = FactScope(
        ref=ref, commit_sha=commit, overlay_hash=overlay, overlay_generation=generation,
        snapshot_id=snapshot,
    )
    return service.view(project_id, scope)


@router.get("/{project_id}/facts/history")
def get_fact_history(
    project_id: UUID, service: Service, ref: Annotated[BranchRef, Query()],
    subject: Annotated[str, Query(min_length=1, max_length=200)],
) -> FactHistoryView:
    return service.history(project_id, ref, subject)


@router.post("/{project_id}/facts/invalidate")
def invalidate_facts(project_id: UUID, request: InvalidateRequest, service: Service) -> InvalidationView:
    return service.invalidate(project_id, request)


@router.post("/{project_id}/facts/review")
def review_fact(project_id: UUID, request: ReviewFact, service: Service) -> GraphFact:
    return service.review(project_id, request)
