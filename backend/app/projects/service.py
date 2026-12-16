"""Project registration, approved plan execution, and read-only board state."""

from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple
from uuid import UUID, uuid4, uuid5

from app.contracts.domain import ExecutionState, Project, Snapshot, Task
from app.db import Database, Policy, Ref, Run, UnitOfWork, WriteConflict
from app.scheduler import Scheduler, SchedulerError, register_tasks
from app.scheduler.dag import ordered_tasks

from .clone import CloneError, GitHubCloner
from .git import ProjectRepository
from .models import (
    Board, BranchList, Plan, PlanDraft, PlanEdit, ProjectClone, ProjectRegistration, RunRequest, TaskAction,
)
from .runs import StartedRun


class ProjectError(ValueError):
    def __init__(self, code: str, message: str, *, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class Registration(NamedTuple):
    project: Project
    created: bool


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _project(repos: UnitOfWork) -> Project:
    project = repos.projects.get()
    if project is None:
        raise ProjectError("project_not_found", "Project does not exist", status=404)
    return project


def _plan(repos: UnitOfWork, plan_id: UUID) -> Plan:
    plan = repos.planning.plan(plan_id)
    if plan is None:
        raise ProjectError("plan_not_found", "Plan does not exist in this project", status=404)
    return plan


def _committed_snapshot(project_id: UUID, ref: str, commit_sha: str) -> Snapshot:
    return Snapshot(
        id=uuid5(project_id, f"{ref}\0{commit_sha}"), project_id=project_id,
        ref=ref, commit_sha=commit_sha,
    )


def _snapshot(repos: UnitOfWork, project_id: UUID, ref: str, commit_sha: str) -> Snapshot:
    scope = _committed_snapshot(project_id, ref, commit_sha)
    return repos.snapshots.get(scope.id) or scope


def _task_draft(repos: UnitOfWork, project: Project, draft: PlanDraft, *, run_id: UUID | None = None) -> tuple[Task, ...]:
    tasks = {task.id: task for task in repos.tasks.list()}
    planned = []
    for request in draft.tasks:
        if request.id in tasks:
            raise SchedulerError("duplicate_task", "Every plan task must have a unique, unused ID")
        task = Task(
            id=request.id, project_id=project.id, run_id=run_id, title=request.title, harness=request.harness,
            acceptance=request.acceptance, target_ref=request.target_ref or project.integration_ref,
            planned_paths=request.planned_paths, dependency_ids=request.dependency_ids, owner_id=request.owner_id,
        )
        tasks[task.id] = task
        planned.append(task)
    ordered_tasks(tasks)
    return tuple(planned)


class ProjectService:
    def __init__(self, database: Database) -> None:
        self._database = database
        self._managed_root = database.path.parent / "workspaces"
        self._cloner = GitHubCloner(database.path.parent / "clones", self._managed_root)

    def _checkout(self, root: Path) -> ProjectRepository:
        return ProjectRepository(root, self._managed_root)

    def projects(self) -> tuple[Project, ...]:
        with self._database.read(UUID(int=0)) as repos:
            return repos.planning.list_projects()

    def clone(self, request: ProjectClone) -> Registration:
        try:
            with self._cloner.checkout(request.github_url, request.integration_ref) as (path, ref):
                return self.register(ProjectRegistration(
                    repo_root=str(path), integration_ref=ref, goal=request.goal,
                    managed_integration=request.managed_integration,
                ))
        except CloneError as error:
            raise ProjectError(error.code, str(error), status=error.status) from None

    def register(self, request: ProjectRegistration) -> Registration:
        try:
            path = Path(request.repo_root)
            if not path.is_absolute():
                raise ValueError("Expected an absolute checkout path")
            git = self._checkout(path)
            repo_key = git.identity()
        except (OSError, ValueError):
            raise ProjectError(
                "invalid_checkout", "Provide the absolute root of an existing Git checkout", status=422,
            ) from None
        try:
            sha = git.ref_head(request.integration_ref)
        except (OSError, ValueError):
            raise ProjectError(
                "invalid_integration_ref", "Select an existing local branch with a commit", status=422,
            ) from None
        project_id = uuid4()
        with self._database.transaction(project_id) as repos:
            known = repos.planning.by_repository(repo_key)
            if known is not None:
                if (known.integration_ref, known.goal) != (request.integration_ref, request.goal):
                    raise ProjectError("project_exists", "This repository already has a registered project")
                return Registration(known, False)
            target = request.integration_ref
            if request.managed_integration:
                try:
                    target = git.create_integration(project_id, sha)
                except (OSError, ValueError):
                    raise ProjectError("integration_unavailable", "Cannot create a dedicated integration branch.") from None
            project = Project(
                id=project_id, repo_root=str(git.root), integration_ref=target,
                goal=request.goal, policy_version=1,
            )
            repos.projects.add(project)
            repos.planning.set_repository_identity(repo_key)
            repos.policies.add(Policy(project_id=project.id, version=1, rules=(), created_at=_now()))
            repos.refs.observe(Ref(
                project_id=project.id, full_ref=project.integration_ref, observed_head_sha=sha,
                state="active", observed_at=_now(),
            ))
            repos.snapshots.add(_committed_snapshot(project.id, project.integration_ref, sha))
            return Registration(project, True)

    def branches(self, project_id: UUID) -> BranchList:
        with self._database.read(project_id) as repos:
            project = _project(repos)
            try:
                git = self._checkout(Path(project.repo_root))
                branches = sorted(git.local_branches(), key=lambda head: (head.ref != project.integration_ref, head.ref))
                dirty = git.dirty()
            except (OSError, ValueError):
                raise ProjectError("checkout_unavailable", "The registered Git checkout could not be inspected") from None
            return BranchList(
                project=project, branches=branches, human_checkout_dirty=dirty,
                snapshots=tuple(_snapshot(repos, project.id, branch.ref, branch.commit_sha) for branch in branches),
            )

    def board(self, project_id: UUID, snapshot_id: UUID, ref: str, commit_sha: str) -> Board:
        with self._database.read(project_id) as repos:
            project = _project(repos)
            snapshot = self._board_snapshot(repos, project, snapshot_id, ref, commit_sha)
            return Board(scope=snapshot, tasks=tuple(repos.tasks.for_ref(ref)))

    def _board_snapshot(self, repos: UnitOfWork, project: Project, snapshot_id: UUID, ref: str,
                        commit_sha: str) -> Snapshot:
        try:
            current = self._checkout(Path(project.repo_root)).ref_head(ref)
        except (OSError, ValueError):
            raise ProjectError("snapshot_changed", "The requested branch is unavailable. Refresh the snapshots.") from None
        snapshot = _snapshot(repos, project.id, ref, current)
        if (snapshot.id, current) != (snapshot_id, commit_sha):
            raise ProjectError("snapshot_changed", "The requested branch snapshot changed. Refresh the snapshots.")
        return snapshot

    def plans(self, project_id: UUID) -> tuple[Plan, ...]:
        with self._database.read(project_id) as repos:
            _project(repos)
            return repos.planning.plans()

    def create_plan(self, project_id: UUID, draft: PlanDraft) -> Plan:
        with self._database.transaction(project_id) as repos:
            _task_draft(repos, _project(repos), draft)
            plan = Plan(id=uuid4(), project_id=project_id, draft=draft, created_at=_now())
            repos.planning.add_plan(plan)
            return plan

    def edit_plan(self, project_id: UUID, plan_id: UUID, request: PlanEdit) -> Plan:
        with self._database.transaction(project_id) as repos:
            project = _project(repos)
            plan = self._draft_at_version(repos, plan_id, request.expected_version)
            _task_draft(repos, project, request.draft)
            return self._change_plan(repos, plan, draft=request.draft)

    def approve_plan(self, project_id: UUID, plan_id: UUID, expected_version: int) -> Plan:
        with self._database.transaction(project_id) as repos:
            project = _project(repos)
            plan = self._draft_at_version(repos, plan_id, expected_version)
            _task_draft(repos, project, plan.draft)
            return self._change_plan(repos, plan, state="approved", approved_at=_now())

    def _draft_at_version(self, repos: UnitOfWork, plan_id: UUID, expected_version: int) -> Plan:
        plan = _plan(repos, plan_id)
        if plan.version != expected_version:
            raise WriteConflict("The plan version changed")
        if plan.state != "draft":
            raise ProjectError("plan_approved", "The approved plan is sealed. Draft a new plan to change it.")
        return plan

    def _change_plan(self, repos: UnitOfWork, plan: Plan, **fields: object) -> Plan:
        updated = Plan.model_validate({**plan.model_dump(), **fields, "version": plan.version + 1})
        if not repos.planning.update_draft(updated, plan.version):
            raise WriteConflict("The plan version changed")
        return updated

    def start_run(self, project_id: UUID, request: RunRequest, key: str) -> tuple[StartedRun, bool]:
        with self._database.transaction(project_id) as repos:
            project = _project(repos)
            existing = repos.planning.run_for_key(key)
            if existing is not None:
                if (existing["plan_id"], existing["plan_version"]) != (str(request.plan_id), request.expected_version):
                    raise ProjectError("idempotency_conflict", "This idempotency key belongs to a different run request")
                run = repos.runs.get(UUID(existing["run_id"]))
                snapshot = repos.snapshots.get(UUID(existing["integration_snapshot_id"]))
                return StartedRun(
                    plan_id=request.plan_id, plan_version=request.expected_version, run=run,
                    integration_snapshot=snapshot, tasks=tuple(task for task in repos.tasks.list() if task.run_id == run.id),
                ), False
            plan = _plan(repos, request.plan_id)
            if plan.state != "approved":
                raise ProjectError("plan_not_approved", "Approve the plan before starting a run")
            if plan.version != request.expected_version:
                raise WriteConflict("The approved plan version changed")
            if repos.planning.run_for_plan(plan.id) is not None:
                raise ProjectError("run_exists", "This approved plan already has a run")
            try:
                git = self._checkout(Path(project.repo_root))
                sha = git.ref_head(project.integration_ref)
            except (OSError, ValueError):
                raise ProjectError("integration_unavailable", "The project's integration branch is unavailable") from None
            run = Run(
                id=uuid4(), project_id=project.id, state=ExecutionState.READY,
                budgets={"max_attempts": plan.draft.max_attempts}, created_at=_now(),
            )
            tasks = _task_draft(repos, project, plan.draft, run_id=run.id)
            scope = _snapshot(repos, project_id, project.integration_ref, sha)
            if repos.snapshots.get(scope.id) is None:
                repos.snapshots.add(scope)
            repos.runs.add(run)
            # Pin existing feature inputs separately. A branch created later cannot silently become a run input.
            inputs = {scope.ref: scope}
            extra_refs = {task.target_ref for task in tasks} - {project.integration_ref}
            if extra_refs:
                for head in git.local_branches():
                    if head.ref in extra_refs:
                        branch = _snapshot(repos, project_id, head.ref, head.commit_sha)
                        if repos.snapshots.get(branch.id) is None:
                            repos.snapshots.add(branch)
                        repos.planning.add_branch_input(run.id, branch.ref, branch.id)
                        inputs[branch.ref] = branch
            created = register_tasks(repos, tasks)
            from app.knowledge.decisions import record_requirement
            for task in created:
                if task.target_ref in inputs:
                    record_requirement(repos, inputs[task.target_ref], plan, task)
            repos.planning.add_run_start(plan, key, run.id, scope.id)
            return StartedRun(
                plan_id=plan.id, plan_version=plan.version, run=run, integration_snapshot=scope, tasks=created,
            ), True

    def task_action(self, project_id: UUID, task_id: UUID, request: TaskAction) -> Task:
        with self._database.read(project_id) as repos:
            project = _project(repos)
            self._board_snapshot(repos, project, request.snapshot_id, request.ref, request.commit_sha)
            task = repos.tasks.get(task_id)
            if task is None:
                raise ProjectError("task_not_found", "Task does not exist in this project", status=404)
            if task.target_ref != request.ref:
                raise ProjectError("scope_mismatch", "Task is outside the selected branch snapshot")
        scheduler = Scheduler(self._database)
        if request.action == "retry":
            return scheduler.retry(project_id, task_id, expected_version=request.expected_version)
        return scheduler.control(
            project_id, task_id, request.action, expected_version=request.expected_version, owner_id=request.owner_id,
            harness=request.harness,
        )
