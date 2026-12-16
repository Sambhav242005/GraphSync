"""Authenticated structural graph routes."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from app.api.projects import authenticate
from app.contracts.domain import ApiError, BranchRef, CommitSha
from app.knowledge.architecture import Architecture, ArchitectureRequest, ArchitectureService
from app.knowledge.decisions import Decision, Facts, FactService
from app.knowledge.graph import GraphService
from app.knowledge.graph_types import GraphView, IndexGraphRequest
from app.knowledge.overlay import GraphOverlayService, GraphOverlayUpdate, GraphOverlayView
from app.knowledge.queries import QueryResult, QueryService, ReadQuery
from app.knowledge.source_edit import (
    CitationRequest, GraphEditPreview, GraphEditPreviewRequest, GraphSourceService, GraphSourceView,
)

router = APIRouter(
    prefix="/api/v1/projects", tags=["knowledge"], dependencies=[Depends(authenticate)],
    responses={status: {"model": ApiError} for status in (401, 403, 404, 409, 422, 503)},
)


def _service(request: Request) -> GraphService:
    return request.app.state.graph_service


Service = Annotated[GraphService, Depends(_service)]


def _sources(request: Request) -> GraphSourceService:
    return GraphSourceService(request.app.state.database, request.app.state.graph_service)


SourceService = Annotated[GraphSourceService, Depends(_sources)]


def _overlays(request: Request) -> GraphOverlayService:
    return request.app.state.graph_overlay_service


OverlayService = Annotated[GraphOverlayService, Depends(_overlays)]


@router.get("/{project_id}/knowledge/graph")
def get_graph(
    project_id: UUID, service: Service, snapshot: Annotated[UUID, Query()],
    ref: Annotated[BranchRef, Query()], commit: Annotated[CommitSha, Query()],
) -> GraphView:
    return service.get(project_id, IndexGraphRequest(snapshot_id=snapshot, ref=ref, commit_sha=commit))


@router.post("/{project_id}/knowledge/graph/index")
def index_graph(project_id: UUID, request: IndexGraphRequest, service: Service) -> GraphView:
    return service.publish_workspace(project_id, request)


@router.post("/{project_id}/knowledge/graph/query")
def scoped_query(project_id: UUID, command: ReadQuery, request: Request) -> QueryResult:
    return QueryService(request.app.state.database).query(project_id, command)


@router.post("/{project_id}/knowledge/graph/architecture")
def architecture(project_id: UUID, command: ArchitectureRequest, request: Request) -> Architecture:
    return ArchitectureService(request.app.state.database).view(project_id, command)


@router.post("/{project_id}/knowledge/graph/citation", responses={413: {"model": ApiError}})
def citation(project_id: UUID, command: CitationRequest, service: SourceService) -> GraphSourceView:
    return service.citation(project_id, command, command.evidence_id, command.as_of)


@router.post("/{project_id}/knowledge/graph/facts")
def get_facts(project_id: UUID, command: IndexGraphRequest, request: Request) -> Facts:
    return FactService(request.app.state.database).get(project_id, command)


@router.post("/{project_id}/knowledge/graph/decide")
def approve_decision(project_id: UUID, command: Decision, request: Request) -> Facts:
    return FactService(request.app.state.database).decide(project_id, command)


@router.get("/{project_id}/knowledge/graph/source", responses={413: {"model": ApiError}})
def get_graph_source(
    project_id: UUID, service: SourceService, snapshot: Annotated[UUID, Query()],
    ref: Annotated[BranchRef, Query()], commit: Annotated[CommitSha, Query()], evidence: Annotated[UUID, Query()],
) -> GraphSourceView:
    scope = IndexGraphRequest(snapshot_id=snapshot, ref=ref, commit_sha=commit)
    return service.get(project_id, scope, evidence)


@router.post("/{project_id}/knowledge/graph/edits/preview", responses={413: {"model": ApiError}})
def preview_graph_edit(project_id: UUID, request: GraphEditPreviewRequest, service: SourceService) -> GraphEditPreview:
    return service.preview(project_id, request)


@router.post("/{project_id}/knowledge/graph/overlays", status_code=201, responses={413: {"model": ApiError}})
def create_graph_overlay(project_id: UUID, request: GraphEditPreviewRequest, service: OverlayService) -> GraphOverlayView:
    return service.create(project_id, request)


@router.get("/{project_id}/knowledge/graph/overlays/{session_id}")
def get_graph_overlay(
    project_id: UUID, session_id: UUID, service: OverlayService, snapshot: Annotated[UUID, Query()],
    ref: Annotated[BranchRef, Query()], commit: Annotated[CommitSha, Query()],
) -> GraphOverlayView:
    scope = IndexGraphRequest(snapshot_id=snapshot, ref=ref, commit_sha=commit)
    return service.get(project_id, scope, session_id)


@router.post("/{project_id}/knowledge/graph/overlays/{session_id}", responses={413: {"model": ApiError}})
def update_graph_overlay(
    project_id: UUID, session_id: UUID, request: GraphOverlayUpdate, service: OverlayService,
) -> GraphOverlayView:
    return service.update(project_id, request, session_id)
