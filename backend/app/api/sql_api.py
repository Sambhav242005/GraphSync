"""Read-only scoped SQL and the living-architecture / context projection API.

SQL access is not arbitrary SQL. Clients choose one allowlisted, project-scoped
materialized view and structured filters; every value is bound as a parameter. Raw
statements, mutations, ATTACH, extensions, arbitrary paths and cross-scope reads are
denied before a query is issued. The same router also publishes the human-readable
architecture, retrieval and versioned-context endpoints so all new routes can be
wired with one import.
"""

from dataclasses import dataclass
import re
from time import monotonic
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field, model_validator

from app.api.projects import authenticate
from app.contracts.domain import ApiError, BranchRef, CommitSha, ContentHash, Contract, Nonnegative, Positive
from app.knowledge.facts import FactScope, FactsService
from app.knowledge.manifests import (
    ContextManifest, ContextRecord, ContextSnapshot, ManifestService,
)
from app.knowledge.retrieval import (
    ArchitectureHistory, ArchitectureView, BranchComparison, RetrievalRequest, RetrievalResult,
    RetrievalRouter, architecture_history, build_living_architecture, compare_branches,
)
from app.projects.service import ProjectError


router = APIRouter(
    prefix="/api/v1/projects", tags=["living-knowledge"], dependencies=[Depends(authenticate)],
    responses={status: {"model": ApiError} for status in (401, 403, 404, 408, 409, 422, 503)},
)

MAX_ROWS = 200
MAX_RESPONSE_BYTES = 262_144
MAX_QUERY_SECONDS = 1.0
_SAFE_VALUE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_:.\-]{0,119}$")
_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|vacuum|reindex|replace|"
    r"trigger|begin|commit|rollback|savepoint|load_extension|writefile|readfile|edit|shell|system|exec)\b",
    re.IGNORECASE,
)


def _deny(code: str, message: str, *, status: int = 403) -> None:
    raise ProjectError(code, message, status=status)


def _safe(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    if "\x00" in value or ";" in value or ".." in value or "/" in value or "\\" in value:
        _deny("sql_denied", f"The {field} filter contains a disallowed path or statement.")
    if not _SAFE_VALUE.fullmatch(value) or _FORBIDDEN.search(value):
        _deny("sql_denied", f"The {field} filter is not an allowlisted value.")
    return value


def _service(request: Request, name: str, factory):
    service = getattr(request.app.state, name, None)
    if service is None:
        service = factory()
        setattr(request.app.state, name, service)
    return service


def _facts(request: Request) -> FactsService:
    return _service(request, "facts_service", lambda: FactsService(
        request.app.state.database, request.app.state.project_service,
    ))


def _manifests(request: Request) -> ManifestService:
    return _service(request, "manifest_service", lambda: ManifestService(request.app.state.database))


def _graph(request: Request):
    return getattr(request.app.state, "graph_service", None)


def _answerer(request: Request):
    def answer(project_id: UUID, ask):
        service = getattr(request.app.state, "knowledge_service", None)
        return service.ask(project_id, ask) if service is not None else None
    return answer


Facts = Annotated[FactsService, Depends(_facts)]
Manifests = Annotated[ManifestService, Depends(_manifests)]


@dataclass(frozen=True)
class ViewDefinition:
    description: str
    sql: str
    filters: dict[str, str]


_VIEWS: dict[str, ViewDefinition] = {
    "facts": ViewDefinition(
        "Effective structural, semantic, intentional and operational facts at one revision.",
        """SELECT ref, commit_sha, layer, subject_id, predicate, status, source_path, start_line,
                  end_line, version, created_at FROM graph_facts
           WHERE project_id=? AND tombstone=0""",
        {"ref": "ref", "commit": "commit_sha", "subject": "subject_id", "status": "status"},
    ),
    "units": ViewDefinition(
        "System, Feature and Code semantic units with source-backed status.",
        """SELECT ref, commit_sha, kind, title, summary, status, version, created_at
           FROM semantic_units WHERE project_id=?""",
        {"ref": "ref", "commit": "commit_sha", "kind": "kind", "status": "status"},
    ),
    "reviews": ViewDefinition(
        "Operator reviews and disputes for one fact.",
        """SELECT fact_id, expected_version, status, description, created_at
           FROM fact_reviews WHERE project_id=?""",
        {"subject": "fact_id"},
    ),
    "branches": ViewDefinition(
        "Observed project branches and their heads.",
        "SELECT full_ref, observed_head_sha, state, observed_at FROM refs WHERE project_id=?",
        {"ref": "full_ref"},
    ),
    "snapshots": ViewDefinition(
        "Immutable branch snapshots recorded for this project.",
        "SELECT id, ref, commit_sha, state, graph_revision FROM snapshots WHERE project_id=?",
        {"ref": "ref", "commit": "commit_sha"},
    ),
    "architecture": ViewDefinition(
        "Human-readable architecture units with their evidence status.",
        """SELECT ref, commit_sha, kind, title, summary, flow_json, status, evidence_json
           FROM semantic_units WHERE project_id=?""",
        {"ref": "ref", "commit": "commit_sha", "kind": "kind", "status": "status"},
    ),
}


class SqlViewInfo(Contract):
    name: str
    description: str
    filters: tuple[str, ...]
    max_rows: Positive = MAX_ROWS


class SqlQuery(Contract):
    view: str = Field(min_length=1, max_length=40)
    ref: BranchRef | None = None
    commit: CommitSha | None = None
    subject: str | None = None
    status: str | None = None
    kind: str | None = None
    limit: Positive = 100
    statement: str | None = None
    path: str | None = None

    def enforce(self) -> None:
        """Deny before any SQL is issued; kept out of validation so denials stay 403."""
        if self.statement is not None:
            _deny("sql_statement_denied", "Raw SQL statements are not accepted. Choose an allowlisted view.")
        if self.path is not None:
            _deny("sql_arbitrary_path", "Arbitrary file paths are not available through the SQL API.")
        if self.limit > MAX_ROWS:
            _deny("sql_limit_exceeded", f"At most {MAX_ROWS} rows can be returned.", status=422)
        for value in (self.subject, self.status, self.kind):
            if value is not None and len(value) > 120:
                _deny("sql_denied", "The filter is too long.")


class SqlResult(Contract):
    view: str
    columns: tuple[str, ...]
    rows: tuple[tuple[str | int | None, ...], ...]
    row_count: Nonnegative
    truncated: bool
    elapsed_ms: Nonnegative
    limits: str


class ScopeInput(Contract):
    ref: BranchRef
    commit: CommitSha
    overlay: ContentHash | None = None
    generation: Nonnegative | None = None
    snapshot: UUID | None = None

    @model_validator(mode="after")
    def check(self) -> "ScopeInput":
        if (self.overlay is None) != (self.generation is None):
            raise ValueError("An overlay requires both its hash and generation")
        return self

    def scope(self) -> FactScope:
        return FactScope(
            ref=self.ref, commit_sha=self.commit, overlay_hash=self.overlay,
            overlay_generation=self.generation, snapshot_id=self.snapshot,
        )


class CompareInput(ScopeInput):
    compare_ref: BranchRef
    compare_commit: CommitSha


class ContextInput(Contract):
    session: str = Field(min_length=1, max_length=120)
    ref: BranchRef | None = None
    commit: CommitSha | None = None


class AckInput(ContextInput):
    version: Positive


def _selector(view: str, filters: dict[str, str], query: SqlQuery) -> tuple[str, list[str]]:
    sql = _VIEWS[view].sql
    values: list[str] = []
    for field, column in filters.items():
        value = getattr(query, field)
        if value is None:
            continue
        if field in {"subject", "status", "kind"}:
            value = _safe(value, field)
        sql += f" AND {column}=?"
        values.append(str(value))
    return sql + f" ORDER BY 1 DESC LIMIT {MAX_ROWS}", values


def _stop_on_timeout(connection, deadline: float):
    def check() -> int:
        return 1 if monotonic() > deadline else 0
    connection.set_progress_handler(check, 20_000)


@router.get("/{project_id}/sql/views")
def sql_views() -> tuple[SqlViewInfo, ...]:
    return tuple(SqlViewInfo(
        name=name, description=definition.description,
        filters=tuple(definition.filters), max_rows=MAX_ROWS,
    ) for name, definition in _VIEWS.items())


@router.post("/{project_id}/sql/query")
def sql_query(project_id: UUID, query: SqlQuery, request: Request) -> SqlResult:
    query.enforce()
    definition = _VIEWS.get(query.view)
    if definition is None:
        _deny("sql_view_denied", "This materialized view is not allowlisted.")
    sql, values = _selector(query.view, definition.filters, query)
    started = monotonic()
    with request.app.state.database.read(project_id) as repos:
        repos.connection.execute("SELECT 1 FROM projects WHERE id=?", (str(project_id),)).fetchone() or _deny(
            "project_not_found", "Project does not exist", status=404,
        )
        _stop_on_timeout(repos.connection, started + MAX_QUERY_SECONDS)
        try:
            cursor = repos.connection.execute(sql, (str(project_id), *values))
            columns = tuple(description[0] for description in cursor.description or ())
            rows_list: list[tuple[str | int | None, ...]] = []
            size = 0
            truncated = False
            for row in cursor:
                if len(rows_list) >= min(query.limit, MAX_ROWS):
                    truncated = True
                    break
                converted = tuple(value for value in row)
                size += sum(len(str(value)) for value in converted)
                if size > MAX_RESPONSE_BYTES:
                    truncated = True
                    break
                rows_list.append(converted)
        except ProjectError:
            raise
        except Exception as error:
            if "interrupt" in str(error).casefold():
                _deny("sql_timeout", "The query exceeded its time budget.", status=408)
            _deny("sql_denied", "The query could not be executed safely.")
        finally:
            repos.connection.set_progress_handler(None, 0)
    return SqlResult(
        view=query.view, columns=columns, rows=tuple(rows_list), row_count=len(rows_list),
        truncated=truncated or len(rows_list) >= min(query.limit, MAX_ROWS),
        elapsed_ms=int((monotonic() - started) * 1000),
        limits=f"rows<={MAX_ROWS}, time<={MAX_QUERY_SECONDS}s, response<={MAX_RESPONSE_BYTES} bytes",
    )


def _unresolved(graph, project_id: UUID, scope: FactScope) -> tuple[str, ...]:
    if graph is None:
        return ()
    try:
        from app.knowledge.graph_types import IndexGraphRequest
        view = graph.get(project_id, IndexGraphRequest(
            snapshot_id=scope.identity(project_id), ref=scope.ref, commit_sha=scope.commit_sha,
        ))
        return tuple(dict.fromkeys(
            edge.name for edge in view.edges if edge.resolution == "unresolved"
        ))[:12]
    except (ProjectError, OSError, ValueError, AttributeError):
        return ()


@router.get("/{project_id}/living/architecture")
def living_architecture(
    project_id: UUID, service: Facts, request: Request, ref: Annotated[BranchRef, Query()],
    commit: Annotated[CommitSha, Query()], overlay: Annotated[ContentHash | None, Query()] = None,
    generation: Annotated[Nonnegative | None, Query()] = None,
    snapshot: Annotated[UUID | None, Query()] = None,
) -> ArchitectureView:
    scope = FactScope(ref=ref, commit_sha=commit, overlay_hash=overlay,
                      overlay_generation=generation, snapshot_id=snapshot)
    return build_living_architecture(
        service, project_id, scope, unresolved=_unresolved(_graph(request), project_id, scope),
    )


@router.get("/{project_id}/living/history")
def living_history(
    project_id: UUID, service: Facts, ref: Annotated[BranchRef, Query()],
    units: Annotated[str, Query(min_length=1, max_length=900)],
) -> ArchitectureHistory:
    return architecture_history(service, project_id, ref, tuple(unit for unit in units.split(",") if unit))


@router.post("/{project_id}/living/compare")
def living_compare(project_id: UUID, body: CompareInput, service: Facts) -> BranchComparison:
    return compare_branches(service, project_id, body.scope(), FactScope(
        ref=body.compare_ref, commit_sha=body.compare_commit,
        overlay_hash=body.overlay, overlay_generation=body.generation,
    ))


@router.post("/{project_id}/living/retrieve")
def living_retrieve(project_id: UUID, body: RetrievalRequest, request: Request) -> RetrievalResult:
    return RetrievalRouter(_facts(request), _graph(request), _answerer(request)).run(project_id, body)


def _records(view: ArchitectureView) -> tuple[ContextRecord, ...]:
    records: list[ContextRecord] = []
    units = ([view.system] if view.system else []) + list(view.features) + list(view.code)
    for unit in units:
        records.append(ContextRecord(
            id=unit.id, kind=unit.level.value, title=unit.title, text=unit.summary,
            status=unit.status, ref=unit.ref, commit_sha=unit.commit_sha,
            path=unit.evidence[0].path if unit.evidence else None,
            evidence_id=unit.evidence[0].id if unit.evidence else None,
        ))
    return tuple(records[:16])


@router.get("/{project_id}/context/state")
def context_state(
    project_id: UUID, service: Manifests, session: Annotated[str, Query(min_length=1, max_length=120)],
    ref: Annotated[BranchRef | None, Query()] = None,
) -> ContextSnapshot:
    return service.state(project_id, session, ref)


@router.post("/{project_id}/context/subscribe")
def context_subscribe(project_id: UUID, body: ScopeInput, service: Manifests,
                      session: Annotated[str, Query(min_length=1, max_length=120)]) -> ContextSnapshot:
    return service.subscribe(project_id, session, body.scope())


@router.post("/{project_id}/context/invalidate")
def context_invalidate(project_id: UUID, body: ScopeInput, service: Manifests,
                       facts: Facts, request: Request) -> ContextManifest:
    scope = body.scope()
    view = build_living_architecture(
        facts, project_id, scope, unresolved=_unresolved(_graph(request), project_id, scope),
    )
    return service.invalidate(project_id, scope, _records(view))


@router.post("/{project_id}/context/deliver")
def context_deliver(project_id: UUID, body: ContextInput, service: Manifests,
                    session: Annotated[str | None, Query(min_length=1, max_length=120)] = None) -> ContextSnapshot:
    return service.next_turn(project_id, session or body.session, body.ref)


@router.post("/{project_id}/context/ack")
def context_ack(project_id: UUID, body: AckInput, service: Manifests) -> ContextSnapshot:
    return service.ack(project_id, body.session, body.version, body.ref)
