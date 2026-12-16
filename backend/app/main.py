"""FastAPI entry point and v1 contract publication."""

import json
from contextlib import asynccontextmanager
from copy import deepcopy
import os
from pathlib import Path
import sqlite3

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic.json_schema import models_json_schema

from .api.catalog_api import router as catalog_router
from .api.events import router as events_router
from .api.execution_api import router as execution_router
from .api.facts_api import router as facts_router
from .api.graph import router as graph_router
from .api.graph_edit_branch import router as graph_edit_branch_router
from .api.graph_search import router as graph_search_router
from .api.knowledge import models_router, router as knowledge_router
from .api.notes import router as notes_router
from .api.projects import router as projects_router
from .api.settings_api import router as settings_router
from .api.skills import router as skills_router
from .api.sql_api import (
    AckInput, CompareInput, ContextInput, ScopeInput, SqlQuery, SqlResult, SqlViewInfo,
    router as living_router,
)
from .capabilities.prefilter import (
    CatalogView, ClarificationInboxView, ClarificationRecord, InvocationAuditView, ManifestView, TriageResult,
)
from .capabilities.skills import SkillDetailView, SkillListView, SkillRankView, SkillSelectionView, SkillService
from .chat.executor import GraphToolExecutor
from .chat.types import ChatMessage, ChatRequest, ChatReply, ChatToolCall, ChatUsage
from .contracts.domain import ApiError, Event, Evidence, GraphRecord, Health, Project, Snapshot, Task, Usage
from .db import Database, WriteConflict
from .execution.types import (
    CheckExecution, DispatchDecision, ExecutionStatusView, MergeDecision, PreviewDecision,
    ProviderCapabilities, RepairDecision,
)
from .execution.wiring import build_execution_service
from .integrations.ollama import LocalModels
from .knowledge.ask_service import KnowledgeService
from .knowledge.ask_types import KnowledgeAnswer, KnowledgeComparison
from .knowledge.facts import (
    ExtractionCall, FactScope, FactsService, FactsView, FactHistoryView, GraphFact, ReviewFact, SemanticUnit,
)
from .knowledge.graph import GraphService
from .knowledge.history import HistoryService
from .knowledge.incremental import InvalidateRequest, InvalidationView
from .knowledge.history_types import ChangeDetail, MapHistoryView, MapItem, MapView, TimelineView
from .knowledge.manifests import ContextSnapshot, ManifestService
from .knowledge.retrieval import ArchitectureHistory, ArchitectureView, BranchComparison, CompactRecord, RetrievalResult
from .knowledge.overlay import GraphOverlayService
from .knowledge.search import GraphSearchService
from .knowledge.source_edit import GraphSourceService
from .projects.service import ProjectError, ProjectService
from .providers.hosted import HostedModelService
from .providers.settings import ModelSettingsInput, ModelSettingsView, ProviderProbe
from .scheduler import SchedulerError
from .telemetry.replay import ReplayService


@asynccontextmanager
async def lifespan(app: FastAPI):
    default_path = Path(__file__).resolve().parents[2] / ".graphsync" / "factory.sqlite3"
    database = Database(Path(os.environ.get("GRAPHSYNC_DB_PATH", default_path)))
    database.migrate()
    if os.getenv("GRAPHSYNC_HOSTED") != "1" and not os.getenv("GRAPHSYNC_PUBLIC_ORIGIN"):
        from .agents.recovery import reconcile
        reconcile(database)
    from .agents.inspection import Inspections
    app.state.database = database
    app.state.inspections = Inspections(database)
    app.state.project_service = ProjectService(database)
    app.state.execution_factory = lambda project_id: build_execution_service(database, project_id)
    app.state.event_replay = ReplayService(database, app.state.project_service)
    app.state.graph_service = GraphService(database, app.state.project_service)
    app.state.graph_overlay_service = GraphOverlayService(GraphSourceService(database, app.state.graph_service))
    app.state.graph_search = GraphSearchService(app.state.graph_service)
    app.state.skill_service = SkillService(database, app.state.project_service)
    app.state.history_service = HistoryService(database, app.state.project_service)
    app.state.knowledge_service = KnowledgeService(
        database, app.state.graph_service, app.state.skill_service, app.state.history_service,
    )
    app.state.facts_service = FactsService(database, app.state.project_service)
    app.state.manifest_service = ManifestService(database)
    app.state.hosted_service = HostedModelService(
        database, graph_service=app.state.graph_service, project_service=app.state.project_service,
        tool_executor=GraphToolExecutor(database, app.state.graph_service, app.state.knowledge_service),
    )
    pool = None
    if os.getenv("GRAPHSYNC_HOSTED") != "1" and not os.getenv("GRAPHSYNC_PUBLIC_ORIGIN"):
        from .agents.pool import WorkerPool
        pool = WorkerPool(database)
        pool.start()
    try:
        yield
    finally:
        if pool:
            pool.close()


app = FastAPI(title="GraphSync", version="1.0.0", lifespan=lifespan)
app.include_router(projects_router)
app.include_router(settings_router)
app.include_router(catalog_router)
app.include_router(execution_router)
app.include_router(events_router)
app.include_router(facts_router)
app.include_router(graph_router)
app.include_router(graph_edit_branch_router)
app.include_router(graph_search_router)
app.include_router(notes_router)
app.include_router(skills_router)
app.include_router(knowledge_router)
app.include_router(models_router)
app.include_router(living_router)


def _error(status: int, code: str, message: str, *, retryable: bool = False) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    problem = ApiError(code=code, message=message, retryable=retryable)
    return JSONResponse(problem.model_dump(mode="json"), status_code=status, headers=headers)


@app.exception_handler(ProjectError)
def project_error(_request: Request, error: ProjectError) -> JSONResponse:
    return _error(error.status, error.code, str(error))


@app.exception_handler(SchedulerError)
def scheduler_error(_request: Request, error: SchedulerError) -> JSONResponse:
    status = 404 if error.code in {"project_not_found", "task_not_found", "run_not_found"} else 409
    return _error(status, error.code, str(error))


@app.exception_handler(WriteConflict)
def write_conflict(_request: Request, error: WriteConflict) -> JSONResponse:
    return _error(409, "version_conflict", str(error), retryable=True)


@app.exception_handler(RequestValidationError)
def invalid_request(_request: Request, _error_details: RequestValidationError) -> JSONResponse:
    return _error(422, "invalid_request", "Check the project request fields and required parameters")


@app.exception_handler(sqlite3.Error)
def storage_error(_request: Request, _error_details: sqlite3.Error) -> JSONResponse:
    return _error(503, "storage_unavailable", "Project storage is temporarily unavailable", retryable=True)


@app.get("/api/v1/health", response_model=Health)
def health() -> Health:
    return Health()


def contract_openapi() -> dict:
    """Publish shared wire types independently of route implementation order."""
    schema = deepcopy(app.openapi())
    models = (
        ApiError, Event, Evidence, GraphRecord, Health, Project, Snapshot, Task, Usage,
        SkillDetailView, SkillListView, SkillRankView, SkillSelectionView,
        TimelineView, ChangeDetail, MapView, MapItem, MapHistoryView,
        KnowledgeAnswer, KnowledgeComparison, LocalModels,
        ChatMessage, ChatRequest, ChatReply, ChatToolCall, ChatUsage,
        ModelSettingsInput, ModelSettingsView, ProviderProbe,
        FactScope, GraphFact, SemanticUnit, ExtractionCall, ReviewFact,
        FactsView, FactHistoryView, InvalidateRequest, InvalidationView,
        SqlViewInfo, SqlQuery, SqlResult, ScopeInput, CompareInput, ContextInput, AckInput,
        ContextSnapshot, ArchitectureView, ArchitectureHistory, BranchComparison, CompactRecord, RetrievalResult,
        CatalogView, ManifestView, InvocationAuditView, ClarificationInboxView, ClarificationRecord, TriageResult,
        CheckExecution, DispatchDecision, ExecutionStatusView, MergeDecision, PreviewDecision,
        ProviderCapabilities, RepairDecision,
    )
    _, definitions = models_json_schema(
        [(model, "serialization") for model in models], ref_template="#/components/schemas/{model}"
    )
    schema["components"]["schemas"].update(definitions["$defs"])
    return schema


if __name__ == "__main__":
    print(json.dumps(contract_openapi(), indent=2))
