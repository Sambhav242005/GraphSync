"""Read a board snapshot and replay the associated project event sequence."""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from app.contracts.domain import BranchRef, CommitSha, Contract, Event, Snapshot
from app.db import Database, UnitOfWork
from app.projects.models import Board
from app.projects.service import ProjectError, ProjectService

ResetReason = Literal[
    "snapshot_changed", "cursor_invalid", "cursor_scope_mismatch", "history_gap", "replay_limit",
]
MAX_SQLITE_SEQUENCE = 2**63 - 1


class StreamScope(Contract):
    project_id: UUID
    snapshot_id: UUID
    ref: BranchRef
    commit_sha: CommitSha


class StreamReset(Contract):
    reason: ResetReason


@dataclass(frozen=True)
class Cursor:
    project_id: UUID
    snapshot_id: UUID
    sequence: int

    @classmethod
    def parse(cls, value: str) -> "Cursor":
        project, snapshot, sequence = value.split(".")
        if not 1 <= len(sequence) <= 19 or not sequence.isascii() or not sequence.isdecimal():
            raise ValueError("Invalid event sequence")
        cursor = cls(UUID(project), UUID(snapshot), int(sequence))
        if cursor.sequence > MAX_SQLITE_SEQUENCE or cursor.encode() != value:
            raise ValueError("Invalid event cursor")
        return cursor

    def encode(self) -> str:
        return f"{self.project_id}.{self.snapshot_id}.{self.sequence}"


@dataclass(frozen=True)
class Frame:
    kind: Literal["snapshot", "change", "cursor", "reset"]
    data: Contract | None = None
    cursor: Cursor | None = None

    def encode(self) -> bytes:
        event_id = f"id: {self.cursor.encode()}\n" if self.cursor else ""
        data = self.data.model_dump_json() if self.data is not None else "{}"
        return f"{event_id}event: {self.kind}\ndata: {data}\n\n".encode("utf-8")


@dataclass(frozen=True)
class ReplayBatch:
    frames: tuple[Frame, ...]
    cursor: Cursor | None = None
    caught_up: bool = True


def _reset(reason: ResetReason) -> ReplayBatch:
    return ReplayBatch((Frame("reset", data=StreamReset(reason=reason)),))


def _cursor(scope: StreamScope, sequence: int) -> Cursor:
    return Cursor(scope.project_id, scope.snapshot_id, sequence)


def _visible(event: Event, scope: StreamScope) -> bool:
    return (
        event.project_id == scope.project_id and event.ref == scope.ref
        and (event.snapshot_id is None or event.snapshot_id == scope.snapshot_id)
    )


class ReplayService:
    def __init__(self, database: Database, projects: ProjectService, *, page_size: int = 100,
                 replay_limit: int = 1_000) -> None:
        if not 1 <= page_size <= min(replay_limit, 1_000):
            raise ValueError("Invalid replay limits")
        self._database = database
        self._projects = projects
        self._page_size = page_size
        self._replay_limit = replay_limit

    def _snapshot(self, repos: UnitOfWork, scope: StreamScope) -> Snapshot | None:
        project = repos.projects.get()
        if project is None:
            raise ProjectError("project_not_found", "Project does not exist", status=404)
        try:
            return self._projects._board_snapshot(
                repos, project, scope.snapshot_id, scope.ref, scope.commit_sha,
            )
        except ProjectError as error:
            if error.code != "snapshot_changed":
                raise
            return None

    def open(self, scope: StreamScope, last_event_id: str | None = None) -> ReplayBatch:
        with self._database.read(scope.project_id) as repos:
            snapshot = self._snapshot(repos, scope)
            if snapshot is None:
                return _reset("snapshot_changed")
            if not last_event_id:
                cursor = _cursor(scope, repos.events.head())
                board = Board(scope=snapshot, tasks=tuple(repos.tasks.for_ref(scope.ref)))
                return ReplayBatch((Frame("snapshot", board, cursor),), cursor)
            try:
                cursor = Cursor.parse(last_event_id)
            except ValueError:
                return _reset("cursor_invalid")
            if cursor != _cursor(scope, cursor.sequence):
                return _reset("cursor_scope_mismatch")
            batch = self._page(repos, scope, cursor)
            if batch.cursor is not None and not batch.frames:
                return ReplayBatch((Frame("cursor", cursor=cursor),), cursor)
            return batch

    def poll(self, scope: StreamScope, cursor: Cursor) -> ReplayBatch:
        if cursor != _cursor(scope, cursor.sequence):
            return _reset("cursor_scope_mismatch")
        with self._database.read(scope.project_id) as repos:
            if self._snapshot(repos, scope) is None:
                return _reset("snapshot_changed")
            return self._page(repos, scope, cursor)

    def _page(self, repos: UnitOfWork, scope: StreamScope, cursor: Cursor) -> ReplayBatch:
        position = cursor.sequence
        head = repos.events.head()
        if position > head:
            return _reset("history_gap")
        if position != 0:
            entry = repos.events.after(position - 1, limit=1)
            if not entry or entry[0].seq != position:
                return _reset("history_gap")
        if head - position > self._replay_limit:
            return _reset("replay_limit")
        limit = min(head - position, self._page_size)
        if not limit:
            return ReplayBatch((), cursor)
        events = repos.events.after(position, limit=limit)
        if len(events) != limit or any(event.seq != position + index for index, event in enumerate(events, 1)):
            return _reset("history_gap")
        frames = [
            Frame("change", event, _cursor(scope, event.seq)) for event in events if _visible(event, scope)
        ]
        latest = _cursor(scope, events[-1].seq)
        if not frames or frames[-1].cursor != latest:
            frames.append(Frame("cursor", cursor=latest))
        return ReplayBatch(tuple(frames), latest, latest.sequence == head)
