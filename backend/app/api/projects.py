"""Authenticated v1 routes for project and plan management."""

from hmac import compare_digest
import os
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.agents.access import AccessCommand, AccessView, manage_access
from app.agents.verification import VerificationArtifact, VerificationHistory, VerificationService
from app.agents.workforce import Workforce, workforce
from app.knowledge.graph_types import IndexGraphRequest
from app.agents.pool import QueueCommand, QueueView, manage
from app.agents.board import HarnessCommand, HarnessResult, execute
from app.agents.local import Blocked
from app.agents.chat import ChatResult, Conversation, chat
from app.contracts.domain import ApiError, BranchRef, CommitSha, Project, Task
from app.projects.models import (
    Board, BranchList, Plan, PlanDraft, PlanEdit, ProjectClone, ProjectRegistration, RunRequest, TaskAction, VersionRequest,
)
from app.projects.overview import OverviewRequest, WorkspaceOverview, overview
from app.projects.runs import StartedRun
from app.projects.service import ProjectError, ProjectService

bearer_scheme = HTTPBearer(auto_error=False)


def authenticate(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)]) -> None:
    configured = os.environ.get("GRAPHSYNC_API_TOKEN")
    if not configured:
        raise ProjectError("api_unconfigured", "The local project API is not configured", status=503)
    if credentials is None:
        raise ProjectError("authentication_required", "A local API token is required", status=401)
    if not compare_digest(credentials.credentials.encode(), configured.encode()):
        raise ProjectError("access_denied", "The local API token was rejected", status=403)


def project_service(request: Request) -> ProjectService:
    return request.app.state.project_service


Service = Annotated[ProjectService, Depends(project_service)]
router = APIRouter(
    prefix="/api/v1/projects", tags=["projects"], dependencies=[Depends(authenticate)],
    responses={status: {"model": ApiError} for status in (401, 403, 404, 409, 422, 503)},
)


@router.get("")
def list_projects(service: Service) -> tuple[Project, ...]:
    return service.projects()


@router.post("", status_code=201, responses={200: {"model": Project}})
def register_project(registration: ProjectRegistration, service: Service, response: Response, request: Request) -> Project:
    if registration.managed_integration:
        _local(request)
    if os.environ.get("GRAPHSYNC_HOSTED") == "1":
        raise ProjectError("local_checkout_unavailable", "Import a public GitHub repository in the hosted workspace", status=403)
    project, created = service.register(registration)
    if not created:
        response.status_code = 200
    return project


@router.post("/clone", status_code=201, responses={
    200: {"model": Project}, 502: {"model": ApiError}, 504: {"model": ApiError},
})
def clone_project(clone: ProjectClone, service: Service, response: Response, request: Request) -> Project:
    if clone.managed_integration:
        _local(request)
    project, created = service.clone(clone)
    if not created:
        response.status_code = 200
    return project


@router.get("/{project_id}/branches")
def list_branches(project_id: UUID, service: Service) -> BranchList:
    return service.branches(project_id)


@router.get("/{project_id}/tasks")
def get_board(
    project_id: UUID, service: Service, snapshot: Annotated[UUID, Query()],
    ref: Annotated[BranchRef, Query()], commit: Annotated[CommitSha, Query()],
) -> Board:
    return service.board(project_id, snapshot, ref, commit)


@router.post("/{project_id}/tasks/{task_id}/actions")
def task_action(project_id: UUID, task_id: UUID, action: TaskAction, service: Service) -> Task:
    return service.task_action(project_id, task_id, action)


def _local(request: Request):
    if (os.getenv("GRAPHSYNC_HOSTED") == "1" or os.getenv("GRAPHSYNC_PUBLIC_ORIGIN")
            or not request.client or request.client.host not in {"127.0.0.1", "::1"}):
        raise ProjectError("local_only", "Harness runs require the local workspace.", status=403)


@router.post("/{project_id}/access")
def worker_access(project_id: UUID, command: AccessCommand, request: Request) -> AccessView:
    _local(request)
    try:
        return manage_access(request.app.state.database, project_id, command)
    except Blocked as error:
        raise ProjectError("permission_blocked", str(error)) from None


@router.get("/{project_id}/verification")
def verification_history(project_id: UUID, request: Request, snapshot: UUID, ref: BranchRef, commit: CommitSha,
                         candidate: UUID | None = None) -> VerificationHistory:
    _local(request)
    scope = IndexGraphRequest(snapshot_id=snapshot, ref=ref, commit_sha=commit)
    return request.app.state.inspections.history(project_id, scope, candidate)


@router.post("/{project_id}/verification", status_code=202)
def verify_revision(project_id: UUID, command: IndexGraphRequest, request: Request,
                    background: BackgroundTasks) -> VerificationHistory:
    _local(request)
    return request.app.state.inspections.start(project_id, command, background)


@router.get("/{project_id}/artifacts/{artifact_id}")
def verification_artifact(project_id: UUID, artifact_id: UUID, request: Request, snapshot: UUID, ref: BranchRef,
                          commit: CommitSha, run: UUID, candidate: UUID | None = None) -> VerificationArtifact:
    _local(request)
    scope = IndexGraphRequest(snapshot_id=snapshot, ref=ref, commit_sha=commit)
    return VerificationService(request.app.state.database).artifact(project_id, scope, run, artifact_id, candidate)


@router.post("/{project_id}/workspace")
def branch_overview(project_id: UUID, command: OverviewRequest, request: Request) -> WorkspaceOverview:
    _local(request)
    return overview(request.app.state.database, project_id, command)


@router.post("/{project_id}/workforce")
def worker_activity(project_id: UUID, command: IndexGraphRequest, request: Request) -> Workforce:
    _local(request)
    return workforce(request.app.state.database, project_id, command)


@router.post("/{project_id}/workers")
def workers(project_id: UUID, command: QueueCommand, request: Request) -> QueueView:
    _local(request)
    try:
        return manage(request.app.state.database, project_id, command)
    except Blocked as error:
        raise ProjectError("queue_blocked", str(error)) from None


@router.post("/{project_id}/chat")
def board_chat(project_id: UUID, conversation: Conversation, request: Request) -> ChatResult:
    _local(request)
    try:
        return chat(request.app.state.database, project_id, conversation)
    except Blocked as error:
        raise ProjectError("chat_blocked", str(error)) from None


@router.post("/{project_id}/tasks/{task_id}/harness")
def harness(project_id: UUID, task_id: UUID, command: HarnessCommand, request: Request, background: BackgroundTasks) -> HarnessResult:
    _local(request)
    try:
        return execute(request.app.state.database, project_id, task_id, command, background)
    except Blocked as error:
        raise ProjectError("harness_blocked", str(error)) from None


@router.get("/{project_id}/plans")
def list_plans(project_id: UUID, service: Service) -> tuple[Plan, ...]:
    return service.plans(project_id)


@router.post("/{project_id}/plans", status_code=201)
def draft_plan(project_id: UUID, draft: PlanDraft, service: Service) -> Plan:
    return service.create_plan(project_id, draft)


@router.patch("/{project_id}/plans/{plan_id}")
def edit_plan(project_id: UUID, plan_id: UUID, edit: PlanEdit, service: Service) -> Plan:
    return service.edit_plan(project_id, plan_id, edit)


@router.post("/{project_id}/plans/{plan_id}/approve")
def approve_plan(project_id: UUID, plan_id: UUID, approval: VersionRequest, service: Service) -> Plan:
    return service.approve_plan(project_id, plan_id, approval.expected_version)


@router.post("/{project_id}/runs", status_code=201, responses={200: {"model": StartedRun}})
def start_run(
    project_id: UUID, request: RunRequest, service: Service, response: Response,
    idempotency_key: Annotated[str, Header(pattern=r"^[A-Za-z0-9_.-]{1,128}$")],
) -> StartedRun:
    run, created = service.start_run(project_id, request, idempotency_key)
    if not created:
        response.status_code = 200
    return run
