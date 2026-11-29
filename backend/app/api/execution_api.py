"""Authenticated v1 routes for execution status, dispatch, checks and merge gating."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from app.api.projects import authenticate
from app.contracts.domain import ApiError, Task
from app.db.merge_candidates import MergeCandidate
from app.execution.service import ExecutionService
from app.execution.types import (
    CandidateChecksRequest,
    CheckExecution,
    CheckRequest,
    DispatchDecision,
    DispatchRequest,
    ExecutionStatusView,
    MergeDecision,
    MergeDecisionRequest,
    PreviewDecision,
    PrepareMergeRequest,
    PreviewRequest,
    RepairDecision,
    RepairRequest,
)
from app.projects.models import VersionRequest
from app.scheduler import SchedulerError


def execution_service(request: Request, project_id: UUID) -> ExecutionService:
    """Build a project-scoped service from the factory installed by the lead."""
    factory = getattr(request.app.state, "execution_factory", None)
    if factory is None:
        raise SchedulerError("execution_not_wired", "Install app.state.execution_factory in the lifespan")
    return factory(project_id)


Service = Annotated[ExecutionService, Depends(execution_service)]
router = APIRouter(
    prefix="/api/v1/execution", tags=["execution"], dependencies=[Depends(authenticate)],
    responses={status: {"model": ApiError} for status in (401, 403, 404, 409, 422, 503)},
)


@router.get("/{project_id}/status", response_model=ExecutionStatusView)
def status(service: Service, project_id: UUID, run_id: UUID | None = Query(default=None)) -> ExecutionStatusView:
    return service.status(project_id, run_id=run_id)


@router.get("/{project_id}/checks", response_model=tuple[str, ...])
def available_checks(service: Service, project_id: UUID) -> tuple[str, ...]:
    return service.available_checks


@router.post("/{project_id}/dispatch", response_model=DispatchDecision)
def dispatch(project_id: UUID, request: DispatchRequest, service: Service) -> DispatchDecision:
    return service.dispatch(project_id, request)


@router.post("/{project_id}/reconcile", response_model=tuple[Task, ...])
def reconcile(project_id: UUID, service: Service) -> tuple[Task, ...]:
    return service.reconcile(project_id)


@router.post("/{project_id}/tasks/{task_id}/cancel", response_model=Task)
def cancel(project_id: UUID, task_id: UUID, request: VersionRequest, service: Service) -> Task:
    return service.cancel(project_id, task_id, request.expected_version)


@router.get("/{project_id}/tasks/{task_id}/checks", response_model=tuple[CheckExecution, ...])
def checks(project_id: UUID, task_id: UUID, service: Service) -> tuple[CheckExecution, ...]:
    return service.checks(project_id, task_id)


@router.post("/{project_id}/tasks/{task_id}/checks/run", response_model=CheckExecution)
def run_check(project_id: UUID, task_id: UUID, request: CheckRequest, service: Service) -> CheckExecution:
    if request.task_id != task_id:
        raise SchedulerError("scope_mismatch", "Check request belongs to another task")
    return service.run_check(project_id, request)


@router.post("/{project_id}/tasks/{task_id}/checks/record", response_model=Task)
def record_checks(
    project_id: UUID, task_id: UUID, request: VersionRequest, service: Service,
    snapshot_id: UUID | None = Query(default=None),
) -> Task:
    results = service.checks(project_id, task_id)
    if snapshot_id is not None:
        results = tuple(item for item in results if item.snapshot_id == snapshot_id)
    return service.record_checks(project_id, task_id, results, expected_version=request.expected_version)


@router.post("/{project_id}/tasks/{task_id}/preview", response_model=PreviewDecision)
def preview(
    project_id: UUID, task_id: UUID, request: PreviewRequest, service: Service,
) -> PreviewDecision:
    return service.preview(project_id, task_id, request)


@router.post("/{project_id}/tasks/{task_id}/merge/prepare", response_model=MergeCandidate)
def prepare_merge(
    project_id: UUID, task_id: UUID, request: PrepareMergeRequest, service: Service,
) -> MergeCandidate:
    return service.prepare_merge(project_id, task_id, request)


@router.post("/{project_id}/tasks/{task_id}/merge/checks", response_model=MergeCandidate)
def candidate_checks(
    project_id: UUID, task_id: UUID, request: CandidateChecksRequest, service: Service,
) -> MergeCandidate:
    return service.record_candidate_checks(
        project_id, task_id, request.candidate_id, request.expected_version, request.report,
    )


@router.post("/{project_id}/candidates/{candidate_id}/decide", response_model=MergeDecision)
def decide(
    project_id: UUID, candidate_id: UUID, request: MergeDecisionRequest, service: Service,
) -> MergeDecision:
    return service.decide_merge(project_id, candidate_id, request)


@router.post("/{project_id}/tasks/{task_id}/repair", response_model=RepairDecision)
def repair(project_id: UUID, task_id: UUID, request: RepairRequest, service: Service) -> RepairDecision:
    return service.repair(project_id, task_id, request)
