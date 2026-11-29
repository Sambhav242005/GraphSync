"""Incremental invalidation of branch-scoped facts from commits or dirty overlays.

Changed paths come from HistoryGit; import candidates come from the same
StructuralIndexer helpers used by the structural index. Jobs are fenced by an
expected head and, for overlays, an expected generation. A stale job never
writes a tombstone or marks a semantic unit stale.
"""

from collections import deque
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID, uuid4

from pydantic import model_validator

from app.contracts.domain import (
    BranchRef, CommitSha, ContentHash, Contract, Nonnegative, Project, RepoPath,
)
from app.ingestion.git_source import GitSourceError, TreeEntry
from app.ingestion.incremental import local_import_candidates
from app.ingestion.indexer import StructuralIndexer, _LANGUAGES
from app.ingestion.models import IndexLimits
from app.projects.service import ProjectError, ProjectService

from .history_git import HistoryGit

if TYPE_CHECKING:  # pragma: no cover - import only for type checking, avoids a cycle
    from .facts import FactScope, GraphFact, SemanticUnit, FactsStore, FactsService


class StaleJobError(ProjectError):
    """The job's expected head or overlay generation no longer matches live state."""

    def __init__(self, message: str = "The expected head or overlay generation has changed") -> None:
        super().__init__("stale_job", message, status=409)


class InvalidateRequest(Contract):
    ref: BranchRef
    commit_sha: CommitSha
    expected_head: CommitSha
    overlay_hash: ContentHash | None = None
    expected_generation: Nonnegative = 0
    previous_commit: CommitSha | None = None
    reason: str | None = None

    @model_validator(mode="after")
    def validate_fence(self) -> "InvalidateRequest":
        if self.overlay_hash is None and self.expected_generation:
            raise ValueError("A generation fence requires an overlay")
        return self


class InvalidationView(Contract):
    ref: BranchRef
    commit_sha: CommitSha
    overlay_hash: ContentHash | None = None
    generation: Nonnegative = 0
    changed_paths: tuple[RepoPath, ...] = ()
    affected_dependencies: tuple[str, ...] = ()
    tombstoned_facts: tuple[UUID, ...] = ()
    stale_units: tuple[UUID, ...] = ()
    job_id: UUID
    state: Literal["applied", "rejected"]


class _Plan:
    def __init__(self, scope: "FactScope", prior: "FactScope", paths: tuple[str, ...],
                 dependencies: tuple[str, ...], before: dict[str, bytes],
                 after: dict[str, bytes | None]) -> None:
        self.scope = scope
        self.prior = prior
        self.paths = paths
        self.dependencies = dependencies
        self.before = before
        self.after = after


class FactInvalidator:
    def __init__(self, database: Any, projects: ProjectService | None = None,
                 git_factory: Any = None) -> None:
        self._database = database
        self._projects = projects or ProjectService(database)
        self._git_factory = git_factory

    def _git(self, project: Project) -> HistoryGit:
        factory = self._git_factory or (lambda item: HistoryGit(Path(item.repo_root)))
        try:
            return factory(project)
        except (OSError, ValueError, GitSourceError):
            raise ProjectError("checkout_unavailable", "The registered Git checkout could not be inspected") from None

    def _head(self, git: HistoryGit, ref: str) -> str:
        try:
            return git.ref_head(ref)
        except (OSError, ValueError, GitSourceError):
            raise StaleJobError("The expected branch head is unavailable") from None

    def run(self, project_id: UUID, request: InvalidateRequest) -> InvalidationView:
        from .facts import FactScope, FactsStore

        job_id = uuid4()
        with self._database.transaction(project_id) as repos:
            project = repos.projects.get()
            if project is None:
                raise ProjectError("project_not_found", "Project does not exist", status=404)
            FactsStore(repos.connection, project_id).start_job(job_id, request)
        try:
            with self._database.read(project_id) as repos:
                project = repos.projects.get()
                if project is None:
                    raise ProjectError("project_not_found", "Project does not exist", status=404)
                store = FactsStore(repos.connection, project_id)
                git = self._git(project)
                plan = self._plan(store, project, git, request)
            # The read connection cannot write; apply commits in its own transaction.
            with self._database.transaction(project_id) as repos:
                store = FactsStore(repos.connection, project_id)
                result = self._apply(store, git, request, plan, job_id)
                for event, payload in (
                    ("knowledge.fact.changed", {
                        "commit": request.commit_sha, "overlay": request.overlay_hash,
                        "paths": list(plan.paths),
                        "tombstones": [str(value) for value in result.tombstoned_facts],
                    }),
                    ("semantic.invalidated", {
                        "commit": request.commit_sha, "overlay": request.overlay_hash,
                        "stale_units": [str(value) for value in result.stale_units],
                    }),
                ):
                    repos.events.append(event, payload, ref=request.ref)
        except BaseException as error:
            with self._database.transaction(project_id) as repos:
                FactsStore(repos.connection, project_id).finish_job(
                    job_id, state="rejected", detail=str(error)[:300],
                )
            raise
        return result

    def _plan(self, store: "FactsStore", project: Project, git: HistoryGit,
              request: InvalidateRequest) -> _Plan:
        from .facts import FactScope

        head = self._head(git, request.ref)
        if head != request.expected_head or request.commit_sha != head:
            raise StaleJobError("The branch moved after the job was scheduled")
        if request.overlay_hash is None:
            parent = request.previous_commit
            if parent is None:
                try:
                    entry = git.log(head, git.branches(), 1)[0]
                    parent = entry.parents[0] if entry.parents else None
                except (IndexError, OSError, ValueError, GitSourceError):
                    parent = None
            paths, _ = git.paths_changed(head, parent) if parent else ((), False)
            before, _ = git.file_bytes(parent, paths)
            after, _ = git.file_bytes(head, paths)
            prior = FactScope(ref=request.ref, commit_sha=parent or head)
            scope = FactScope(ref=request.ref, commit_sha=head)
        else:
            try:
                captured = git.capture(request.ref, head)
            except ProjectError as error:
                raise StaleJobError(f"The dirty overlay could not be captured: {error}") from None
            if captured is None or captured.digest != request.overlay_hash:
                raise StaleJobError("The dirty overlay changed before the job was applied")
            watched = store.watched(request.ref)
            if watched != (head, request.overlay_hash, request.expected_generation):
                raise StaleJobError("The overlay generation changed before the job was applied")
            current = request.expected_generation
            paths = tuple(sorted(captured.files))
            before, _ = git.file_bytes(head, paths)
            after = captured.files
            prior = scope = FactScope(
                ref=request.ref, commit_sha=head, overlay_hash=request.overlay_hash,
                overlay_generation=current,
            )
        dependencies = self._dependencies(project, paths, before, after)
        return _Plan(scope, prior, paths, dependencies, before, after)

    def _apply(self, store: "FactsStore", git: HistoryGit, request: InvalidateRequest,
               plan: _Plan, job_id: UUID) -> InvalidationView:
        # Recheck at the commit boundary so a ref move during preparation discards the job.
        if self._head(git, request.ref) != request.expected_head:
            raise StaleJobError("The branch moved while the invalidation was applied")
        if request.overlay_hash is not None:
            current = store.watch(request.ref, request.expected_head, request.overlay_hash)
            if current != request.expected_generation:
                raise StaleJobError("The overlay generation changed while the invalidation was applied")
        prior_facts = store.effective(plan.prior)
        prior_units = store.effective_units(plan.prior)
        fact_ids = {fact.id: fact for fact in prior_facts}
        unit_ids = {unit.id: unit for unit in prior_units}
        path_keys = {f"path:{path}" for path in plan.paths} | set(plan.paths)
        seeds = set(plan.dependencies) | path_keys
        seeds.update(dep for fact in prior_facts for dep in fact.dependency_ids if dep in path_keys)
        fact_seeds = {
            fact.id for fact in prior_facts if fact.span is not None and fact.span.path in plan.paths
        }
        fact_seeds.update(fact.id for fact in prior_facts if path_keys & set(fact.dependency_ids))
        fact_seeds.update(value for value in seeds if value in fact_ids)
        selected: dict[UUID, Any] = {key: fact_ids[key] for key in fact_seeds if key in fact_ids}
        queue = deque(selected)
        while queue:
            for dependent in store.reverse(plan.prior, (str(queue.popleft()),)):
                try:
                    key = UUID(dependent)
                except ValueError:
                    continue
                if key in fact_ids and key not in selected:
                    selected[key] = fact_ids[key]
                    queue.append(key)
        affected = set(seeds) | {str(key) for key in selected}
        affected.update(str(fact.id) for fact in selected.values())
        stale: dict[UUID, Any] = {
            unit.id: unit for unit in prior_units
            if (set(unit.dependency_ids) & affected)
            or (set(str(value) for value in unit.evidence_ids) & {str(key) for key in selected})
        }
        unit_queue = deque(stale)
        while unit_queue:
            for dependent in store.reverse(plan.prior, (str(unit_queue.popleft()),)):
                try:
                    key = UUID(dependent)
                except ValueError:
                    continue
                if key in unit_ids and key not in stale:
                    stale[key] = unit_ids[key]
                    unit_queue.append(key)
        tombstones = tuple(store.supersede_fact(fact, plan.prior).id for fact in selected.values())
        stale_units = tuple(store.mark_unit_stale(unit, plan.prior).id for unit in stale.values())
        store.finish_job(job_id, state="applied", detail=f"{len(tombstones)} tombstones, {len(stale_units)} stale units")
        return InvalidationView(
            ref=request.ref, commit_sha=request.commit_sha, overlay_hash=request.overlay_hash,
            generation=plan.scope.overlay_generation or 0,
            changed_paths=tuple(sorted(plan.paths)), affected_dependencies=tuple(sorted(affected)),
            tombstoned_facts=tombstones, stale_units=stale_units, job_id=job_id, state="applied",
        )

    @staticmethod
    def _dependencies(project: Project, paths: tuple[str, ...], before: dict[str, bytes],
                      after: dict[str, bytes | None]) -> tuple[str, ...]:
        indexer = StructuralIndexer(project, limits=IndexLimits(max_records_per_file=96))
        found = set()
        for path in paths:
            found.add(f"path:{path}")
            data = after.get(path)
            if data is None:
                data = before.get(path)
            if data is None:
                continue
            language = _LANGUAGES.get(PurePosixPath(path).suffix.lower())
            if language is None:
                continue
            entry = TreeEntry(path.encode("utf-8"), b"100644", sha256(data).hexdigest(), len(data))
            try:
                file = indexer._parse(path, entry, language, data)
            except (OSError, UnicodeError, ValueError):
                continue
            for record in file.records:
                if record.kind != "import" or not record.target:
                    continue
                for candidate in local_import_candidates(file, record.target):
                    found.add(f"path:{candidate}")
        return tuple(sorted(found))
