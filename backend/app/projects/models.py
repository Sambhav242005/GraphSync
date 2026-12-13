"""Project, branch, board and run API records."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from app.contracts.domain import BranchRef, CommitSha, Contract, Harness, Positive, Project, RepoPath, Snapshot, Task, UtcTimestamp

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4_000)]


class ProjectRegistration(Contract):
    managed_integration: bool = False
    repo_root: Annotated[str, Field(min_length=1, max_length=4_096)]
    integration_ref: BranchRef
    goal: Text


class ProjectClone(Contract):
    managed_integration: bool = False
    github_url: Annotated[str, Field(min_length=1, max_length=512)]
    goal: Text
    integration_ref: BranchRef | None = None


class BranchHead(Contract):
    ref: BranchRef
    commit_sha: CommitSha


class BranchList(Contract):
    project: Project
    branches: tuple[BranchHead, ...]
    snapshots: tuple[Snapshot, ...]
    human_checkout_dirty: bool


class Board(Contract):
    mode: Literal["live"] = "live"
    scope: Snapshot
    tasks: tuple[Task, ...]


class TaskDraft(Contract):
    harness: Harness = "ollama"
    id: UUID
    title: Title
    acceptance: Annotated[tuple[Text, ...], Field(min_length=1, max_length=100)]
    target_ref: BranchRef | None = None
    planned_paths: Annotated[tuple[RepoPath, ...], Field(max_length=100)] = ()
    dependency_ids: Annotated[tuple[UUID, ...], Field(max_length=200)] = ()
    owner_id: UUID | None = None


class PlanDraft(Contract):
    requirements: Text
    tasks: Annotated[tuple[TaskDraft, ...], Field(min_length=1, max_length=200)]
    max_attempts: Annotated[int, Field(strict=True, ge=1, le=20)] = 3


class VersionRequest(Contract):
    expected_version: Positive


class PlanEdit(VersionRequest):
    draft: PlanDraft


class Plan(Contract):
    id: UUID
    project_id: UUID
    state: Literal["draft", "approved"] = "draft"
    version: Positive = 1
    draft: PlanDraft
    created_at: UtcTimestamp
    approved_at: UtcTimestamp | None = None


class RunRequest(VersionRequest):
    plan_id: UUID


class TaskAction(VersionRequest):
    action: Literal["pause", "resume", "cancel", "reassign", "retry", "set_harness"]
    harness: Harness | None = None
    snapshot_id: UUID
    ref: BranchRef
    commit_sha: CommitSha
    owner_id: UUID | None = None

    @model_validator(mode="after")
    def check_harness(self):
        if (self.action == "set_harness") != (self.harness is not None):
            raise ValueError("Supply a harness only for set_harness")
        if self.action == "set_harness" and self.owner_id is not None:
            raise ValueError("Owner and harness changes are separate actions")
        return self
