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

from .api.events import router as events_router
from .api.graph import router as graph_router
from .api.graph_edit_branch import router as graph_edit_branch_router
from .api.graph_search import router as graph_search_router
from .api.notes import router as notes_router
from .api.projects import router as projects_router
from .api.skills import router as skills_router
from .capabilities.skills import SkillDetailView, SkillListView, SkillRankView, SkillSelectionView, SkillService
from .contracts.domain import ApiError, Event, Evidence, GraphRecord, Health, Project, Snapshot, Task, Usage
from .db import Database, WriteConflict
from .knowledge.graph import GraphService
from .knowledge.overlay import GraphOverlayService
from .knowledge.search import GraphSearchService
from .knowledge.source_edit import GraphSourceService
from .projects.service import ProjectError, ProjectService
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
    app.state.event_replay = ReplayService(database, app.state.project_service)
    app.state.graph_service = GraphService(database, app.state.project_service)
    app.state.graph_overlay_service = GraphOverlayService(GraphSourceService(database, app.state.graph_service))
    app.state.graph_search = GraphSearchService(app.state.graph_service)
    app.state.skill_service = SkillService(database, app.state.project_service)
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
app.include_router(events_router)
app.include_router(graph_router)
app.include_router(graph_edit_branch_router)
app.include_router(graph_search_router)
app.include_router(notes_router)
app.include_router(skills_router)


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
    )
    _, definitions = models_json_schema(
        [(model, "serialization") for model in models], ref_template="#/components/schemas/{model}"
    )
    schema["components"]["schemas"].update(definitions["$defs"])
    return schema


if __name__ == "__main__":
    print(json.dumps(contract_openapi(), indent=2))
