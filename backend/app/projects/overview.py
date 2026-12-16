"""Read committed Git differences and local integration history without touching a checkout."""

from pathlib import Path
from typing import Literal
from uuid import UUID

from app.agents.context import safe_text
from app.agents.repository import eligible
from app.contracts.domain import BranchRef, CommitSha, Contract, Nonnegative, RepoPath, Snapshot
from app.db.merge_candidates import CandidateState
from app.ingestion.git_source import GitSource, GitSourceError
from app.knowledge.decisions import clean
from app.knowledge.graph_types import IndexGraphRequest

from .service import ProjectError, ProjectService


class OverviewRequest(IndexGraphRequest):
    compare_to: IndexGraphRequest | None = None
    path: RepoPath | None = None


class BranchLane(Contract):
    snapshot: Snapshot
    checkout: Literal["registered", "managed", "other", "none"]
    dirty: bool | None
    ahead: Nonnegative | None
    behind: Nonnegative | None
    base_sha: CommitSha | None
    task_id: UUID | None
    title: str | None
    target_ref: BranchRef | None
    integration: str | None
    worker: str | None
    overlay_generation: Nonnegative | None


class QueueEntry(Contract):
    id: UUID
    source_ref: BranchRef
    source_sha: CommitSha
    target_ref: BranchRef
    expected_target_sha: CommitSha
    candidate_sha: CommitSha | None
    state: CandidateState
    title: str | None
    task_id: UUID | None
    current: bool
    approved: bool
    reason: str | None
    exit_codes: tuple[int | None, ...]


class FileChange(Contract):
    path: RepoPath
    status: Literal["A", "D", "M", "R", "T"]
    former_path: RepoPath | None


class OutgoingCommit(Contract):
    sha: CommitSha
    timestamp: int


class WorkspaceComparison(Contract):
    target: Snapshot
    ahead: Nonnegative
    behind: Nonnegative
    common_base: CommitSha | None
    overlap: tuple[RepoPath, ...] | None
    overlap_truncated: bool
    files: tuple[FileChange, ...]
    withheld: Nonnegative
    truncated: bool
    commits: tuple[OutgoingCommit, ...]
    path: RepoPath | None
    patch: str | None


class WorkspaceOverview(Contract):
    scope: Snapshot
    integration_ref: BranchRef
    branches: tuple[BranchLane, ...]
    branches_truncated: bool
    detached_count: Nonnegative
    queue: tuple[QueueEntry, ...]
    queue_truncated: bool
    comparison: WorkspaceComparison | None


def _changes(git, before, after):
    return git.changes(before, after, max_bytes=512_000) if before != after else ()


def _file(change):
    try:
        path = change.path.decode()
        prior = change.former_path.decode() if change.former_path else None
        if eligible(path) and (not prior or eligible(prior)):
            return FileChange(path=path, former_path=prior, status=change.status)
    except ValueError:
        pass
    return None


def _patch(git, before, after, chosen):
    if chosen and chosen.status != "T":
        try:
            for commit in (before, after):
                entries = git.tree(commit, [chosen.path], max_bytes=1024)
                if any(e.mode not in {b"100644", b"100755"} or e.size is None or e.size > 65536 or
                       e.path != chosen.path.encode() for e in entries):
                    raise ValueError
                if not all(safe_text(data.decode()) for data in git.blobs(entries).values()):
                    raise ValueError
            patch = git.patch(before, after, chosen.path)
            if patch and safe_text(patch) and all(c.isprintable() or c in "\t\n\r" for c in patch):
                return patch
        except ValueError:
            pass
    raise ProjectError("diff_restricted", "This diff is unavailable, restricted or too large to display.", status=403)


def _compare(git, scope, target, path):
    before, after = target.commit_sha, scope.commit_sha
    ahead, behind = git.distance(after, before)
    changes = _changes(git, before, after)
    files = tuple(f for change in changes if (f := _file(change)))
    base = git.common_base(after, before)
    overlap = None
    hidden = False
    if base:
        def paths(commit):
            return {name for change in _changes(git, base, commit) for name in (change.former_path, change.path)
                    if name}
        shared = paths(before) & paths(after)
        overlap = tuple(sorted(name for item in shared if eligible(name := item.decode(errors="replace")))[:100])
        hidden = len(overlap) != len(shared)
    selected = next((item for item in files if item.path == path), None)
    return WorkspaceComparison(
        target=target, ahead=ahead, behind=behind, common_base=base, overlap=overlap, overlap_truncated=hidden,
        files=files[:400], withheld=len(changes)-len(files), truncated=len(files) > 400,
        commits=tuple(OutgoingCommit(sha=sha, timestamp=stamp) for sha, stamp in git.outgoing(after, before)),
        path=path, patch=_patch(git, before, after, selected) if path else None,
    )


def _queue_entry(repos, row, heads):
    source = repos.snapshots.get(row.source_snapshot_id)
    link = repos.local_candidates.get(row.id)
    attempt = repos.attempts.get(link.attempt_id) if link else None
    task = repos.tasks.get(attempt.task_id) if attempt else None
    expected = row.candidate_sha if row.state == "published" else row.expected_target_sha
    current = (heads.get(source.ref) == row.source_sha and heads.get(row.target_ref) == expected and
               row.state != "stale" and (not link or (repos.local_candidates.latest(link.attempt_id) == link
               and repos.attempts.latest(task.id).id == attempt.id)))
    return QueueEntry(
        id=row.id, source_ref=source.ref, source_sha=row.source_sha, target_ref=row.target_ref,
        expected_target_sha=row.expected_target_sha, candidate_sha=row.candidate_sha, state=row.state,
        title=clean(task.title) if task else None, task_id=task.id if task else None, current=current,
        approved=row.approval_id is not None, reason=clean(row.reason)[:300] if row.reason else None,
        exit_codes=tuple(item.exit_code for item in row.checks.checks) if row.checks else (),
    )


def _lanes(repos, inventory, snapshots, worktrees, counts):
    ownership = {tree.ref: tree for tree in repos.workspaces.list() if tree.state == "active"}
    outputs = {}
    for output in repos.local_outputs.list():
        tip = repos.snapshots.get(output.snapshot_id)
        outputs[tip.ref, tip.commit_sha] = output.attempt_id
    checkouts = {tree.ref: tree for tree in worktrees if tree.ref}
    for snapshot in snapshots:
        tree = checkouts.get(snapshot.ref)
        owner = ownership.get(snapshot.ref)
        checkout, dirty, generation = "none", None, None
        if tree:
            if tree.path == Path(inventory.project.repo_root):
                checkout, dirty = "registered", inventory.human_checkout_dirty
            elif owner and Path(owner.path) == tree.path:
                checkout = "managed"
                if owner.head_sha == tree.head == snapshot.commit_sha:
                    generation, dirty = owner.overlay_generation, owner.overlay_hash is not None
            else:
                checkout = "other"
        key = outputs.get((snapshot.ref, snapshot.commit_sha)) or (owner.attempt_id if owner else None)
        attempt = repos.attempts.get(key) if key else None
        task = repos.tasks.get(attempt.task_id) if attempt else None
        base = repos.snapshots.get(attempt.snapshot_id) if attempt else None
        ahead, behind = counts.get(snapshot.commit_sha, (None, None))
        yield BranchLane(snapshot=snapshot, checkout=checkout, dirty=dirty, ahead=ahead, behind=behind,
                         base_sha=owner.base_sha if owner else base.commit_sha if base else None,
                         task_id=task.id if task else None, title=clean(task.title) if task else None,
                         target_ref=task.target_ref if task else None,
                         integration=str(task.integration_state) if task else None,
                         worker=attempt.provider if attempt else None, overlay_generation=generation)


def overview(db, project, command):
    service = ProjectService(db)
    inventory = service.branches(project)
    root, integration = Path(inventory.project.repo_root), inventory.project.integration_ref
    heads = {s.ref: s.commit_sha for s in inventory.snapshots}

    def exact(request):
        selected = next((s for s in inventory.snapshots if s.ref == request.ref and
                         s.id == request.snapshot_id and s.commit_sha == request.commit_sha), None)
        if not selected:
            raise ProjectError("snapshot_changed", "The branch snapshot changed. Refresh branches.")
        return selected

    scope, target = exact(command), exact(command.compare_to) if command.compare_to else None
    if command.path and not target:
        raise ProjectError("missing_target", "Select a comparison target.", status=422)
    snapshots = list(inventory.snapshots)
    if len(snapshots) > 100:
        priority = {integration, scope.ref, target.ref if target else None}
        snapshots.sort(key=lambda s: s.ref not in priority)
    try:
        git = GitSource(root)
        checkouts = service._checkout(root).worktrees()
        counts = git.divergence(heads[integration], heads.values()) if integration in heads else {}
        comparison = _compare(git, scope, target, command.path) if target else None
        with db.read(project) as repos:
            candidates = repos.merge_candidates.recent(scope.ref)
            result = WorkspaceOverview(
                scope=scope, integration_ref=integration, branches_truncated=len(snapshots) > 100,
                branches=tuple(_lanes(repos, inventory, snapshots[:100], checkouts, counts)),
                detached_count=sum(c.ref is None for c in checkouts), comparison=comparison,
                queue=tuple(_queue_entry(repos, row, heads) for row in candidates[:100]),
                queue_truncated=len(candidates) > 100,
            )
        if {s.ref: s.commit_sha for s in service._checkout(root).local_branches()} != heads:
            raise ProjectError("snapshot_changed", "Branches moved during comparison. Refresh branches.")
        return result
    except ProjectError:
        raise
    except (OSError, GitSourceError, ValueError):
        raise ProjectError("workspace_unavailable", "Git could not read this comparison within its limits.") from None
