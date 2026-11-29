"""Authenticated capability catalog, manifest, audit and clarification routes."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field

from app.api.projects import authenticate
from app.capabilities.policy import Selector
from app.capabilities.prefilter import (
    AnswerInput, CapabilityScope, CapabilityService, CatalogView, ClarificationInboxView, ClarificationRecord,
    FailureInput, InvocationAuditView, ManifestView, TriageResult,
)
from app.contracts.domain import ApiError, BranchRef, CommitSha, ContentHash, Contract
from app.contracts.ports import CapabilityId, Selection
from app.projects.service import ProjectError

router = APIRouter(
    prefix="/api/v1/projects", tags=["capabilities"], dependencies=[Depends(authenticate)],
    responses={status: {"model": ApiError} for status in (401, 403, 404, 409, 422, 503)},
)


def _service(request: Request) -> CapabilityService:
    return CapabilityService(request.app.state.database)


Service = Annotated[CapabilityService, Depends(_service)]


def _scope(
    project_id: UUID,
    snapshot: Annotated[UUID, Query()],
    ref: Annotated[BranchRef, Query()],
    commit: Annotated[CommitSha, Query()],
    task: Annotated[UUID, Query()],
    attempt: Annotated[UUID | None, Query()] = None,
    role: Annotated[Selector, Query()] = "operator",
    provider: Annotated[Selector, Query()] = "local",
) -> CapabilityScope:
    return CapabilityScope(
        project_id=project_id, task_id=task, snapshot_id=snapshot, ref=ref, commit_sha=commit,
        attempt_id=attempt, role=role, provider=provider,
    )


Scope = Annotated[CapabilityScope, Depends(_scope)]


class ManifestRequest(Contract):
    capability_ids: tuple[CapabilityId, ...] = ()
    reason_code: Annotated[str, Field(max_length=80)] = "operator"
    expected_schema_hashes: dict[CapabilityId, ContentHash] = {}


@router.get("/{project_id}/capabilities/catalog")
def get_catalog(scope: Scope, service: Service) -> CatalogView:
    return service.catalog_view(scope)


@router.post("/{project_id}/capabilities/manifest")
def get_manifest(scope: Scope, request: ManifestRequest, service: Service) -> ManifestView:
    recommendation = Selection(
        capability_ids=request.capability_ids, reason_code=request.reason_code,
    ) if request.capability_ids else None
    return service.manifest(
        scope, recommendation=recommendation, expected_schema_hashes=request.expected_schema_hashes,
    )


@router.get("/{project_id}/capabilities/audit")
def get_audit(scope: Scope, service: Service) -> InvocationAuditView:
    return service.invocation_audit(scope)


@router.get("/{project_id}/capabilities/clarifications")
def get_clarifications(
    project_id: UUID, service: Service, task: Annotated[UUID | None, Query()] = None,
) -> ClarificationInboxView:
    return service.clarifications(project_id, task_id=task)


@router.post("/{project_id}/capabilities/triage", status_code=201)
def record_triage(project_id: UUID, request: FailureInput, service: Service) -> TriageResult:
    if request.scope.project_id != project_id:
        raise ProjectError("capability_scope_mismatch", "Failure scope does not match the project", status=409)
    return service.triage(request)


@router.post("/{project_id}/capabilities/clarifications/{clarification_id}/answer")
def answer_clarification(
    project_id: UUID, clarification_id: UUID, request: AnswerInput, service: Service,
) -> ClarificationRecord:
    return service.answer(project_id, clarification_id, request)
