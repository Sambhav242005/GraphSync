"""Authenticated, snapshot-scoped project skill discovery, selection and advisory ranking."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from app.api.projects import authenticate
from app.capabilities.skills import (
    AddSkillSource, ChangeSkillSource, SkillDetailView, SkillListView, SkillRankRequest, SkillRankView, SkillScopeRequest,
    SkillSelectionRequest, SkillSelectionView, SkillService,
)
from app.contracts.domain import ApiError, BranchRef, CommitSha
from app.projects.service import ProjectError

router = APIRouter(
    prefix="/api/v1/projects", tags=["capabilities"], dependencies=[Depends(authenticate)],
    responses={status: {"model": ApiError} for status in (401, 403, 404, 409, 422, 503)},
)


def _service(request: Request) -> SkillService:
    return request.app.state.skill_service


Service = Annotated[SkillService, Depends(_service)]


def _scope(
    project_id: UUID,
    snapshot: Annotated[UUID, Query()],
    ref: Annotated[BranchRef, Query()],
    commit: Annotated[CommitSha, Query()],
    path: Annotated[str | None, Query(max_length=512)] = None,
) -> tuple[UUID, SkillScopeRequest, str | None]:
    return project_id, SkillScopeRequest(snapshot_id=snapshot, ref=ref, commit_sha=commit), path


@router.get("/{project_id}/skills")
def list_skills(scope: Annotated[tuple, Depends(_scope)], service: Service) -> SkillListView:
    project_id, request, _ = scope
    return service.list(project_id, request)


@router.get("/{project_id}/skills/detail")
def skill_detail(scope: Annotated[tuple, Depends(_scope)], service: Service) -> SkillDetailView:
    project_id, request, path = scope
    if path is None:
        raise ProjectError("skill_path_required", "Select a discovered skill path", status=422)
    return service.detail(project_id, request, path)


@router.post("/{project_id}/skills/selection")
def select_skill(project_id: UUID, request: SkillSelectionRequest, service: Service) -> SkillSelectionView:
    return service.select(project_id, request)


@router.post("/{project_id}/skills/rank")
def rank_skills(project_id: UUID, request: SkillRankRequest, service: Service) -> SkillRankView:
    return service.rank(project_id, request)


@router.post("/{project_id}/skills/sources")
def add_source(project_id: UUID, request: AddSkillSource, service: Service) -> SkillListView:
    return service.add_source(project_id, request)


@router.post("/{project_id}/skills/sources/refresh")
def refresh_source(project_id: UUID, request: ChangeSkillSource, service: Service) -> SkillListView:
    return service.change_source(project_id, request, remove=False)


@router.post("/{project_id}/skills/sources/remove")
def remove_source(project_id: UUID, request: ChangeSkillSource, service: Service) -> SkillListView:
    return service.change_source(project_id, request, remove=True)
