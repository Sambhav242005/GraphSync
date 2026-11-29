"""Attempt-owned Git worktree provisioning and restart reconciliation."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4, uuid5

from pydantic import TypeAdapter

from app.contracts.domain import RepoPath, Snapshot
from app.db import Database, Ref
from app.db.workspaces import Reservation, Worktree

from .git import GitError, GitRepository, Revision

_path_type = TypeAdapter(RepoPath)


@dataclass(frozen=True)
class BranchAdoption:
    """Operator approval evaluated by the trusted caller and bound to an exact head."""

    ref: str
    head: str
    approval_id: UUID


class WorkspaceService:
    def __init__(self, database: Database, project_id: UUID, dedicated_root: Path) -> None:
        self._db = database
        self._project_id = project_id
        with self._db.read(project_id) as repos:
            project = repos.projects.get()
            owned_paths = {Path(item.path) for item in repos.workspaces.list()}
        if project is None:
            raise ValueError("Project does not exist")
        self._integration_ref = project.integration_ref
        self._root = dedicated_root.resolve()
        self._git = GitRepository(Path(project.repo_root), self._root)
        if any(self._root.is_relative_to(item.path) or (
            item.path.is_relative_to(self._root) and item.path not in owned_paths
        ) for item in self._git.worktrees()):
            raise ValueError("Managed workspace root overlaps an existing checkout")
        self._root.mkdir(parents=True, exist_ok=True)

    def provision(
        self, *, run_id: UUID, task_id: UUID, attempt_id: UUID, base_sha: str,
        adoption: BranchAdoption | None = None,
    ) -> Snapshot:
        ref = adoption.ref if adoption else f"refs/heads/factory/{run_id}/{task_id}/{attempt_id}"
        if ref == self._integration_ref:
            raise ValueError("The integration branch cannot be assigned to an attempt")
        if adoption and adoption.head != base_sha:
            raise ValueError("Branch adoption approval does not match the requested base")
        worktree_id = uuid4()
        worktree = Worktree(
            id=worktree_id, project_id=self._project_id, run_id=run_id, task_id=task_id, attempt_id=attempt_id,
            ref=ref, path=str(self._root / str(worktree_id)), base_sha=base_sha,
            adoption_approval_id=adoption.approval_id if adoption else None,
        )
        with self._db.transaction(self._project_id) as repos:
            task = repos.tasks.get(task_id)
            if task is None or task.run_id != run_id:
                raise ValueError("The task does not belong to the supplied run")
            repos.workspaces.add(worktree)
        try:
            self._git.create(self._path(worktree), ref, base_sha, adopt=adoption is not None)
        except GitError:
            self._record(worktree, None)
            raise
        snapshot = self.refresh(worktree.id)
        if snapshot is None:
            raise GitError("The provisioned worktree could not be identified")
        return snapshot

    def _path(self, worktree: Worktree) -> Path:
        path = Path(worktree.path)
        if path != self._root / str(worktree.id) or path.resolve() != path:
            raise GitError("The recorded worktree path is outside the managed root")
        return path

    def refresh(self, worktree_id: UUID) -> Snapshot | None:
        with self._db.read(self._project_id) as repos:
            worktree = repos.workspaces.get(worktree_id)
        if worktree is None:
            raise ValueError("Unknown worktree")
        path = self._path(worktree)
        registered = next((entry for entry in self._git.worktrees() if entry.path == path), None)
        revision = None
        if registered is not None and registered.ref == worktree.ref:
            revision = self._git.revision(path, worktree.ref)
            if worktree.head_sha is None and revision.head != worktree.base_sha:
                revision = None
        return self._record(worktree, revision)

    def reconcile(self) -> dict[UUID, Snapshot | None]:
        """Recognize completed provisioning and mark missing or moved checkouts unavailable."""
        with self._db.read(self._project_id) as repos:
            worktrees = repos.workspaces.list()
        reconciled = {}
        for worktree in worktrees:
            try:
                reconciled[worktree.id] = self.refresh(worktree.id)
            except (GitError, OSError):
                reconciled[worktree.id] = self._record(worktree, None)
        return reconciled

    def _record(self, previous: Worktree, revision: Revision | None) -> Snapshot | None:
        with self._db.transaction(self._project_id) as repos:
            if repos.workspaces.get(previous.id) != previous:
                raise ValueError("Worktree has a newer observation")
            if revision is None:
                if previous.state != "unavailable":
                    repos.workspaces.observe(previous.model_copy(update={
                        "state": "unavailable", "version": previous.version + 1,
                    }), previous.version)
                return None
            overlay_changed = revision.overlay_hash != previous.overlay_hash
            generation = previous.overlay_generation + int(overlay_changed)
            if previous.state != "active" or revision.head != previous.head_sha or overlay_changed:
                repos.workspaces.observe(previous.model_copy(update={
                    "head_sha": revision.head, "overlay_hash": revision.overlay_hash,
                    "overlay_generation": generation, "state": "active", "version": previous.version + 1,
                }), previous.version)
            snapshot = Snapshot(
                id=uuid5(previous.id, f"{revision.head}:{generation}:{revision.overlay_hash}"),
                project_id=self._project_id, ref=previous.ref, commit_sha=revision.head, worktree_id=previous.id,
                overlay_hash=revision.overlay_hash, overlay_generation=generation if revision.overlay_hash else None,
            )
            existing = repos.snapshots.get(snapshot.id)
            if existing is None:
                repos.snapshots.add(snapshot)
            if previous.head_sha != revision.head:
                repos.refs.observe(Ref(project_id=self._project_id, full_ref=previous.ref,
                                      observed_head_sha=revision.head, state="active",
                                      observed_at=datetime.now(timezone.utc)))
                repos.events.append("branch.head.changed", {"head": revision.head}, snapshot_id=snapshot.id,
                                    run_id=previous.run_id)
            if overlay_changed:
                repos.events.append("worktree.overlay.changed", {"generation": generation}, snapshot_id=snapshot.id,
                                    run_id=previous.run_id)
            return existing or snapshot

    def reserve(self, worktree_id: UUID, attempt_id: UUID, path: str, *, seconds: int = 60) -> Reservation:
        path = _path_type.validate_python(path)
        if not 1 <= seconds <= 3600 or any(
            part.rstrip(" .") != part or part.casefold() == ".git" for part in path.split("/")
        ):
            raise ValueError("Reservation path or lifetime is invalid")
        now = datetime.now(timezone.utc)
        with self._db.transaction(self._project_id) as repos:
            worktree = repos.workspaces.get(worktree_id)
            if worktree is None or worktree.attempt_id != attempt_id:
                raise ValueError("The worktree does not belong to this attempt")
            reservation = repos.workspaces.reserve(worktree, path, now, now + timedelta(seconds=seconds))
            repos.events.append("reservation.changed", {
                "fencing_token": reservation.fencing_token, "path": path, "state": "active",
            }, run_id=worktree.run_id, ref=worktree.ref)
            return reservation

    def release(self, reservation: Reservation) -> bool:
        with self._db.transaction(self._project_id) as repos:
            released = repos.workspaces.release(reservation)
            if released:
                repos.events.append("reservation.changed", {
                    "fencing_token": reservation.fencing_token, "state": "released",
                }, ref=reservation.scope_ref)
            return released
