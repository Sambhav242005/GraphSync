"""Bounded, in-memory structural views of unsaved source replacements."""

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from itertools import islice
from threading import Lock
from time import monotonic
from uuid import UUID, uuid4

from app.contracts.domain import ContentHash, Contract, Positive, RepoPath, Snapshot, UtcTimestamp
from app.ingestion.models import StructuralRecord
from app.ingestion.python_structure import python_records
from app.ingestion.tree_structure import tree_records
from app.projects.service import ProjectError

from .graph_projection import _label
from .graph_types import IndexGraphRequest
from .source_edit import GraphEditPreviewRequest, GraphSourceService, PreparedEdit, SourceSyntax

MAX_SESSIONS = 32
SESSION_SECONDS = 900
MAX_RECORDS = 256


class GraphOverlayUpdate(GraphEditPreviewRequest):
    expected_generation: Positive


class GraphOverlayView(Contract):
    session_id: UUID
    scope: Snapshot
    evidence_id: UUID
    path: RepoPath
    generation: Positive
    buffer_hash: ContentHash
    expires_at: UtcTimestamp
    syntax: SourceSyntax
    records: tuple[StructuralRecord, ...]
    truncated: bool


@dataclass(frozen=True)
class _Session:
    view: GraphOverlayView
    deadline: float


def _redact_record(record: StructuralRecord) -> StructuralRecord:
    return record.model_copy(update={
        "name": _label(record.name),
        "container": _label(record.container) if record.container is not None else None,
        "target": _label(record.target) if record.target is not None else None,
        "span": record.span.model_copy(update={
            "symbol": _label(record.span.symbol) if record.span.symbol is not None else None,
        }),
    })


def _index_buffer(edit: PreparedEdit) -> tuple[tuple[StructuralRecord, ...], bool]:
    preview = edit.preview
    if not preview.syntax.valid:
        return (), False
    language = preview.syntax.language
    try:
        observations = (python_records(edit.updated, preview.path) if language == "python"
                        else tree_records(edit.updated, preview.path, language))
        records = tuple(_redact_record(item) for item in islice(observations, MAX_RECORDS + 1))
    except (SyntaxError, ValueError, RuntimeError, RecursionError):
        raise ProjectError("overlay_index_unavailable", "The unsaved buffer could not be structurally indexed") from None
    return records[:MAX_RECORDS], len(records) > MAX_RECORDS


class GraphOverlayService:
    """Hold local operator sessions independently of committed graph storage."""

    def __init__(self, sources: GraphSourceService, *, max_sessions: int = MAX_SESSIONS,
                 lifetime: int = SESSION_SECONDS, clock: Callable[[], float] = monotonic) -> None:
        if not 1 <= max_sessions <= MAX_SESSIONS or not 1 <= lifetime <= SESSION_SECONDS:
            raise ValueError("Overlay bounds must be within configured limits")
        self._sources = sources
        self._max_sessions = max_sessions
        self._lifetime = lifetime
        self._clock = clock
        self._lock = Lock()
        self._sessions: OrderedDict[UUID, _Session] = OrderedDict()

    def _expire(self, now: float) -> None:
        while self._sessions and next(iter(self._sessions.values())).deadline <= now:
            self._sessions.popitem(last=False)

    def _require(self, project_id: UUID, requested: IndexGraphRequest, session_id: UUID) -> GraphOverlayView:
        self._expire(self._clock())
        session = self._sessions.get(session_id)
        if session is None:
            raise ProjectError("overlay_not_found", "The unsaved graph session was not found or has expired", status=404)
        scope = session.view.scope
        if (scope.project_id, scope.id, scope.ref, scope.commit_sha) != (
            project_id, requested.snapshot_id, requested.ref, requested.commit_sha,
        ):
            raise ProjectError("overlay_not_found", "The unsaved graph session was not found or has expired", status=404)
        return session.view

    def _view(self, session_id: UUID, generation: int, edit: PreparedEdit,
              records: tuple[StructuralRecord, ...], truncated: bool) -> GraphOverlayView:
        preview = edit.preview
        now = datetime.now(timezone.utc)
        return GraphOverlayView(
            session_id=session_id, scope=preview.scope, evidence_id=preview.evidence_id, path=preview.path,
            generation=generation, buffer_hash=sha256(edit.updated).hexdigest(),
            expires_at=now + timedelta(seconds=self._lifetime),
            syntax=preview.syntax, records=records, truncated=truncated,
        )

    def create(self, project_id: UUID, requested: GraphEditPreviewRequest) -> GraphOverlayView:
        edit = self._sources.prepare_edit(project_id, requested)
        records, truncated = _index_buffer(edit)
        self._sources.assert_current(project_id, requested, edit.preview.scope)
        with self._lock:
            now = self._clock()
            self._expire(now)
            if len(self._sessions) >= self._max_sessions:
                self._sessions.popitem(last=False)
            view = self._view(uuid4(), 1, edit, records, truncated)
            self._sessions[view.session_id] = _Session(view, now + self._lifetime)
        return view

    def get(self, project_id: UUID, requested: IndexGraphRequest, session_id: UUID) -> GraphOverlayView:
        with self._lock:
            view = self._require(project_id, requested, session_id)
        self._sources.assert_current(project_id, requested, view.scope)
        return view

    def update(self, project_id: UUID, requested: GraphOverlayUpdate, session_id: UUID) -> GraphOverlayView:
        with self._lock:
            prior = self._require(project_id, requested, session_id)
        if prior.evidence_id != requested.evidence_id:
            raise ProjectError("overlay_evidence_mismatch", "An overlay session cannot change its source evidence")
        if prior.generation != requested.expected_generation:
            raise ProjectError("overlay_version_conflict", "The unsaved graph generation changed")

        edit = self._sources.prepare_edit(project_id, requested)
        if edit.preview.scope != prior.scope or edit.preview.path != prior.path:
            raise ProjectError("snapshot_changed", "The source revision changed. Start a new overlay session.")
        records, truncated = _index_buffer(edit)
        self._sources.assert_current(project_id, requested, prior.scope)
        with self._lock:
            latest = self._require(project_id, requested, session_id)
            if latest.generation != prior.generation:
                raise ProjectError("overlay_version_conflict", "The unsaved graph generation changed")
            view = self._view(session_id, prior.generation + 1, edit, records, truncated)
            self._sessions[session_id] = _Session(view, self._clock() + self._lifetime)
            self._sessions.move_to_end(session_id)
        return view
