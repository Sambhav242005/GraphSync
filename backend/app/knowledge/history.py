"""Branch history, live worktree capture, and semantic map orchestration."""

from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from uuid import UUID, uuid5

from app.contracts.domain import Project, Snapshot
from app.db import Database, UnitOfWork
from app.integrations.ollama import OllamaProvider
from app.db.workspaces import Worktree
from app.projects.service import ProjectError, ProjectService

from .history_git import Captured, HistoryGit, diff_patch
from .history_types import (
    ChangeDetail, CommitEntry, MapDelta, MapHistoryView, MapItem, MapView, OverlayEntry, ReviewMapItem,
    TimelineView,
)
from .semantic import build_map
from .semantic_store import SemanticStore

HISTORY_LIMIT = 80


@dataclass(frozen=True)
class _Capture:
    captured: Captured
    worktree_id: UUID
    generation: int


def _project(repos: UnitOfWork) -> Project:
    project = repos.projects.get()
    if project is None:
        raise ProjectError("project_not_found", "Project does not exist", status=404)
    return project


def _delta(previous: MapView | None, current: MapView | None) -> tuple[MapDelta, bool]:
    if previous is None or current is None:
        return MapDelta(), False
    before = {item.id: item for item in previous.items}
    after = {item.id: item for item in current.items}
    added = tuple(sorted(after.keys() - before.keys()))
    removed = tuple(sorted(before.keys() - after.keys()))
    changed = tuple(sorted(
        key for key in before.keys() & after.keys()
        if (before[key].content_hash, before[key].description, before[key].status, before[key].version)
        != (after[key].content_hash, after[key].description, after[key].status, after[key].version)
    ))
    return MapDelta(added=added, removed=removed, changed=changed), True


class HistoryService:
    """Read immutable Git history and publish semantic projections per revision."""

    def __init__(self, database: Database, projects: ProjectService | None = None,
                 provider_factory: Callable[[], object] | None = None) -> None:
        self._database = database
        self._projects = projects or ProjectService(database)
        self._provider_factory = provider_factory or (lambda: OllamaProvider())

    def _git(self, project: Project) -> HistoryGit:
        try:
            return HistoryGit(Path(project.repo_root))
        except (OSError, ValueError):
            raise ProjectError("checkout_unavailable", "The registered Git checkout could not be inspected") from None

    def _reachable(self, git: HistoryGit, ref: str, commit: str) -> str:
        try:
            head = git.ref_head(ref)
            if head != commit:
                git.assert_reachable(ref, commit)
            return head
        except (OSError, ValueError):
            raise ProjectError("revision_outside_branch", "This commit is outside the selected branch.", status=404) from None

    def _worktree(self, repos: UnitOfWork, ref: str, commit: str, overlay: str | None) -> Worktree | None:
        rows = [
            row for row in repos.workspaces.list()
            if row.state == "active" and row.ref == ref and row.head_sha == commit
        ]
        if overlay:
            exact = [row for row in rows if row.overlay_hash == overlay]
            if exact:
                return exact[0]
        return rows[0] if rows else None

    def _watch_generation(self, project_id: UUID, ref: str, head: str, worktree_id: str, overlay: str) -> int:
        with self._database.read(project_id) as repos:
            row = repos.connection.execute(
                "SELECT head,worktree_id,overlay,generation FROM knowledge_watches WHERE project_id=? AND ref=?",
                (str(project_id), ref),
            ).fetchone()
        if row and (row["head"], row["worktree_id"], row["overlay"]) == (head, worktree_id, overlay):
            return row["generation"]
        return (row["generation"] + 1) if row else int(bool(overlay))

    def _capture(self, project: Project, ref: str, commit: str, overlay: str | None,
                 generation: int | None = None) -> _Capture | None:
        with self._database.read(project.id) as repos:
            worktree = self._worktree(repos, ref, commit, overlay)
        if worktree is not None:
            try:
                captured = HistoryGit(Path(worktree.path)).capture(ref, commit)
            except (OSError, ValueError):
                raise ProjectError("worktree_moved", "The worktree changed while it was inspected.", status=409) from None
            if captured is None:
                return None
            if overlay and captured.digest != overlay:
                raise ProjectError("overlay_stale", "The worktree changed. Refresh the history.", status=409)
            current = worktree.overlay_generation
            if generation is not None and current != generation:
                raise ProjectError("overlay_stale", "The worktree generation changed.", status=409)
            return _Capture(captured, worktree.id, current)
        git = self._git(project)
        try:
            if git.checkout_ref() != ref:
                return None
            captured = git.capture(ref, commit)
        except (OSError, ValueError):
            return None
        if captured is None:
            return None
        if overlay and captured.digest != overlay:
            raise ProjectError("overlay_stale", "The checkout changed. Refresh the history.", status=409)
        worktree_id = uuid5(project.id, f"human-checkout:{ref}")
        return _Capture(captured, worktree_id, self._watch_generation(project.id, ref, commit, str(worktree_id), captured.digest))

    def timeline(self, project_id: UUID, ref: str, *, limit: int = HISTORY_LIMIT) -> TimelineView:
        with self._database.read(project_id) as repos:
            project = _project(repos)
        git = self._git(project)
        try:
            head = git.ref_head(ref)
            branches = git.branches()
            commits = git.log(head, branches, limit)
        except (OSError, ValueError):
            raise ProjectError("history_unavailable", "The selected branch history could not be read", status=409) from None
        overlay = self._capture(project, ref, head, None)
        entry = None
        if overlay is not None:
            entry = OverlayEntry(
                base_sha=head, generation=overlay.generation, content_hash=overlay.captured.digest,
                paths=tuple(sorted(overlay.captured.files)), task_id=None, attempt_id=None,
                worktree_id=overlay.worktree_id, truncated=overlay.captured.truncated,
            )
        return TimelineView(
            ref=ref, head=head, branches=branches, commits=commits, overlay=entry,
            truncated=len(commits) >= limit or bool(entry and entry.truncated),
        )

    def commits_at(self, project_id: UUID, ref: str, commit: str, *, limit: int = 40) -> tuple[CommitEntry, ...]:
        with self._database.read(project_id) as repos:
            project = _project(repos)
        git = self._git(project)
        try:
            self._reachable(git, ref, commit)
            return git.log(commit, git.branches(), limit)
        except (OSError, ValueError):
            raise ProjectError("history_unavailable", "The selected commit history could not be read", status=409) from None

    def detail(self, project_id: UUID, ref: str, commit: str, *, parent: str | None = None,
               overlay: str | None = None, generation: int | None = None) -> ChangeDetail:
        with self._database.read(project_id) as repos:
            project = _project(repos)
        git = self._git(project)
        head = self._reachable(git, ref, commit)
        try:
            entry = git.log(commit, git.branches(), 1)[0]
        except (IndexError, OSError, ValueError):
            raise ProjectError("revision_outside_branch", "The selected commit could not be read.", status=404) from None
        if parent is not None and parent not in entry.parents:
            raise ProjectError("parent_outside_revision", "Choose one of the selected commit's parents.", status=422)
        selected_parent = parent or (entry.parents[0] if entry.parents else None)
        captured = self._capture(project, ref, head, overlay, generation) if overlay else None
        if overlay and captured is None:
            raise ProjectError("overlay_stale", "The worktree no longer has these changes.", status=409)
        try:
            if captured is not None:
                paths = tuple(sorted(captured.captured.files))
                before, _ = git.file_bytes(commit, paths)
                after = captured.captured.files
                patch, truncated = diff_patch(before, after, paths)
                truncated |= captured.captured.truncated
            else:
                paths, truncated = git.paths_changed(commit, selected_parent)
                before, _ = git.file_bytes(selected_parent, paths)
                after, _ = git.file_bytes(commit, paths)
                patch, diff_truncated = diff_patch(before, after, paths)
                truncated |= diff_truncated
        except (OSError, ValueError):
            raise ProjectError("diff_unavailable", "The selected diff could not be read.", status=409) from None
        worktree = None
        if captured is not None:
            with self._database.read(project_id) as repos:
                worktree = repos.workspaces.get(captured.worktree_id)
        with self._database.read(project_id) as repos:
            store = SemanticStore(repos.connection, project_id)
            current = store.read(ref, commit, overlay, captured.generation if captured else 0)
            previous = store.read(ref, selected_parent, "", 0) if selected_parent else None
        delta, compared = _delta(previous, current)
        return ChangeDetail(
            ref=ref, commit=commit, parent=selected_parent, paths=paths, patch=patch, truncated=truncated,
            task_id=worktree.task_id if worktree else None,
            attempt_id=worktree.attempt_id if worktree else None,
            model=None, delta=delta, compared=compared,
        )

    def map(self, project_id: UUID, ref: str, commit: str, *, overlay: str | None = None,
            overlay_generation: int | None = None, refresh: bool = False) -> MapView:
        with self._database.read(project_id) as repos:
            project = _project(repos)
        git = self._git(project)
        head = self._reachable(git, ref, commit)
        captured = self._capture(project, ref, head, overlay, overlay_generation) if overlay else None
        if overlay and captured is None:
            raise ProjectError("overlay_stale", "The worktree no longer has these changes.", status=409)
        generation = captured.generation if captured else 0
        worktree_id = str(captured.worktree_id) if captured else ""
        with self._database.read(project_id) as repos:
            stored = SemanticStore(repos.connection, project_id).read(ref, commit, overlay, generation)
        if stored is not None and not refresh:
            return stored
        if not refresh:
            return MapView(
                ref=ref, commit=commit, overlay=overlay, generation=generation, state="pending",
                items=(), extractor_version="semantic-1",
            )

        def current() -> None:
            if overlay:
                if self._git(project).ref_head(ref) != head:
                    raise ProjectError("snapshot_changed", "The branch moved while the map was built.", status=409)
                again = self._capture(project, ref, head, overlay, generation)
                if again is None or again.captured.digest != overlay:
                    raise ProjectError("overlay_stale", "The worktree changed while the map was built.", status=409)

        view = build_map(
            self._database, project, git, ref, commit, captured.captured if captured else None,
            generation, self._provider_factory(), current,
        )
        with self._database.transaction(project_id) as repos:
            store = SemanticStore(repos.connection, project_id)
            store.save(view)
            repos.events.append("knowledge.fact.changed", {
                "commit": commit, "overlay": overlay, "generation": generation,
                "state": view.state, "items": len(view.items), "model": view.error,
            }, ref=ref)
        return view

    def get_map(self, project_id: UUID, ref: str, commit: str, overlay: str | None = None,
                overlay_generation: int | None = None) -> MapView:
        return self.map(project_id, ref, commit, overlay=overlay,
                        overlay_generation=overlay_generation, refresh=False)

    def review(self, project_id: UUID, request: ReviewMapItem, *, generation: int | None = None) -> MapItem:
        with self._database.read(project_id) as repos:
            project = _project(repos)
        if generation is None:
            captured = self._capture(project, request.ref, request.commit, request.overlay) if request.overlay else None
            generation = captured.generation if captured else 0
        with self._database.transaction(project_id) as repos:
            item = SemanticStore(repos.connection, project_id).review(request, generation)
            repos.events.append("knowledge.fact.changed", {
                "commit": request.commit, "overlay": request.overlay, "item": item.id,
                "status": item.status, "version": item.version,
            }, ref=request.ref)
            return item

    def map_history(self, project_id: UUID, ref: str, item_id: str) -> MapHistoryView:
        with self._database.read(project_id) as repos:
            _project(repos)
            return SemanticStore(repos.connection, project_id).history(ref, item_id)
