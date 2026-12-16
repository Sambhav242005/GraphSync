"""Revision-bound history, semantic map, and local-model routes."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from app.api.projects import authenticate
from app.contracts.domain import ApiError, BranchRef, CommitSha, ContentHash, Nonnegative, Positive
from app.integrations.ollama import LocalModels
from app.knowledge.ask_service import KnowledgeService
from app.knowledge.ask_types import AskRequest, KnowledgeAnswer, KnowledgeComparison
from app.knowledge.history import HistoryService
from app.knowledge.history_types import (
    ChangeDetail, MapHistoryView, MapItem, MapScope, MapView, ReviewMapItem, TimelineView,
)

router = APIRouter(
    prefix="/api/v1/projects", tags=["history"], dependencies=[Depends(authenticate)],
    responses={status: {"model": ApiError} for status in (401, 403, 404, 409, 422, 503)},
)
models_router = APIRouter(
    prefix="/api/v1", tags=["models"], dependencies=[Depends(authenticate)],
    responses={status: {"model": ApiError} for status in (401, 403, 409, 503)},
)


def _history(request: Request) -> HistoryService:
    return request.app.state.history_service


def _knowledge(request: Request) -> KnowledgeService:
    return request.app.state.knowledge_service


History = Annotated[HistoryService, Depends(_history)]
Knowledge = Annotated[KnowledgeService, Depends(_knowledge)]


@router.get("/{project_id}/changes")
def timeline(
    project_id: UUID, service: History, ref: Annotated[BranchRef, Query()],
    limit: Annotated[int, Query(ge=1, le=200)] = 80,
) -> TimelineView:
    return service.timeline(project_id, ref, limit=limit)


@router.get("/{project_id}/changes/detail")
def change_detail(
    project_id: UUID, service: History, ref: Annotated[BranchRef, Query()],
    commit: Annotated[CommitSha, Query()], parent: Annotated[CommitSha | None, Query()] = None,
    overlay: Annotated[ContentHash | None, Query()] = None,
    generation: Annotated[Nonnegative | None, Query()] = None,
) -> ChangeDetail:
    return service.detail(project_id, ref, commit, parent=parent, overlay=overlay, generation=generation)


@router.get("/{project_id}/knowledge/map")
def read_map(
    project_id: UUID, service: History, ref: Annotated[BranchRef, Query()],
    commit: Annotated[CommitSha, Query()], overlay: Annotated[ContentHash | None, Query()] = None,
    generation: Annotated[Nonnegative | None, Query()] = None,
) -> MapView:
    return service.map(project_id, ref, commit, overlay=overlay, overlay_generation=generation)


@router.post("/{project_id}/knowledge/map/refresh")
def refresh_map(project_id: UUID, request: MapScope, service: History) -> MapView:
    return service.map(project_id, request.ref, request.commit, overlay=request.overlay, refresh=True)


@router.post("/{project_id}/knowledge/map/review")
def review_map(project_id: UUID, request: ReviewMapItem, service: History) -> MapItem:
    return service.review(project_id, request)


@router.get("/{project_id}/knowledge/map/history")
def map_history(
    project_id: UUID, service: History, ref: Annotated[BranchRef, Query()],
    item: Annotated[str, Query(min_length=1, max_length=80)],
) -> MapHistoryView:
    return service.map_history(project_id, ref, item)


@router.post("/{project_id}/knowledge/graph/ask")
def ask(project_id: UUID, request: AskRequest, service: Knowledge) -> KnowledgeAnswer:
    return service.ask(project_id, request)


@router.post("/{project_id}/knowledge/graph/compare")
def compare(project_id: UUID, request: AskRequest, service: Knowledge) -> KnowledgeComparison:
    return service.compare(project_id, request)


@models_router.get("/models/local")
def local_models(service: Knowledge) -> LocalModels:
    return service.models()
