"""Verification and operator gates for immutable Git merge candidates."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import TypeAdapter

from app.contracts.domain import CommitSha, Snapshot
from app.contracts.ports import VerificationResult
from app.db import Database, UnitOfWork
from app.db.merge_candidates import CandidateState, MergeCandidate

from .git import GitError
from .merge_git import MergeGit

_sha_type = TypeAdapter(CommitSha)


@dataclass(frozen=True)
class MergeApproval:
    """An operator decision already authenticated by the trusted caller."""

    id: UUID
    candidate_id: UUID
    source_sha: str
    expected_target_sha: str
    candidate_sha: str


class MergeQueue:
    def __init__(
        self, database: Database, project_id: UUID, managed_root: Path, *, owned_integration_ref: str | None = None,
    ) -> None:
        self._db = database
        self._project = project_id
        with database.read(project_id) as repos:
            project = repos.projects.get()
        if project is None:
            raise ValueError("Project does not exist")
        self._target = project.integration_ref
        if owned_integration_ref is not None and owned_integration_ref != self._target:
            raise ValueError("Factory ownership must match the project's integration ref")
        self._owned_target = owned_integration_ref
        self._git = MergeGit(Path(project.repo_root), managed_root.resolve())

    def prepare(self, source_snapshot_id: UUID, expected_target_sha: str) -> MergeCandidate:
        expected_target_sha = _sha_type.validate_python(expected_target_sha)
        with self._db.read(self._project) as repos:
            source = repos.snapshots.get(source_snapshot_id)
        if source is None or source.state == "unavailable" or source.overlay_hash is not None:
            raise ValueError("A committed source snapshot in this project is required")
        if source.ref == self._target:
            raise ValueError("The merge source must be a different branch")

        state: CandidateState = "checking"
        candidate_id = uuid4()
        candidate = None
        reason = None
        if self._target_head() != expected_target_sha:
            state, reason = "stale", "The integration target moved or is unavailable"
        else:
            result = self._git.prepare(expected_target_sha, source.commit_sha)
            if self._target_head() != expected_target_sha:
                state, reason = "stale", "The integration target moved while creating the candidate"
            elif result.conflicts:
                state, reason = "blocked", "Git reported merge conflicts"
            else:
                candidate = Snapshot(id=uuid4(), project_id=self._project, ref=self._target, commit_sha=result.commit)
                self._git.remember_candidate(f"refs/graphsync/candidates/{self._project}/{candidate_id}", candidate.commit_sha)

        record = MergeCandidate(
            id=candidate_id, project_id=self._project, source_snapshot_id=source.id, source_sha=source.commit_sha,
            target_ref=self._target, expected_target_sha=expected_target_sha, state=state, reason=reason,
            candidate_sha=candidate.commit_sha if candidate else None,
            candidate_snapshot_id=candidate.id if candidate else None,
        )
        with self._db.transaction(self._project) as repos:
            if candidate:
                repos.snapshots.add(candidate)
            repos.merge_candidates.add(record)
            self._event(repos, record)
        return record

    def supersede(self, candidate: MergeCandidate) -> MergeCandidate:
        """Retire a reviewed or in-progress candidate after the target has advanced."""
        with self._db.transaction(self._project) as repos:
            current = repos.merge_candidates.get(candidate.id)
            if (current != candidate or current.target_ref != self._target
                    or current.state not in {"checking", "verified", "approved"}
                    or self._target_head() == current.expected_target_sha):
                raise GitError("Merge candidate or target changed during review")
            return self._change(repos, current, "stale", reason="The integration target advanced. Review a new candidate.")

    def block_unreviewed(self, candidate_id: UUID, expected_version: int) -> MergeCandidate:
        with self._db.transaction(self._project) as repos:
            candidate = self._require(repos, candidate_id, expected_version, "checking")
            return self._change(repos, candidate, "blocked",
                reason="The combined files differ from the reviewed proposal. Repair against the new target.")

    def record_checks(self, candidate_id: UUID, expected_version: int, report: VerificationResult) -> MergeCandidate:
        with self._db.transaction(self._project) as repos:
            candidate = self._require(repos, candidate_id, expected_version, "checking")
            if report.snapshot_id != candidate.candidate_snapshot_id or not report.checks:
                raise ValueError("Checks must cover this exact merge candidate")
            if self._target_head() != candidate.expected_target_sha:
                return self._change(repos, candidate, "stale", reason="The integration target moved or is unavailable")
            passing = all(check.state == "exited" and check.exit_code == 0 for check in report.checks)
            return self._change(repos, candidate, "verified" if passing else "blocked", checks=report,
                                reason=None if passing else "Candidate checks failed")

    def approve(self, approval: MergeApproval, expected_version: int) -> MergeCandidate:
        with self._db.transaction(self._project) as repos:
            candidate = self._require(repos, approval.candidate_id, expected_version, "verified")
            if (approval.source_sha, approval.expected_target_sha, approval.candidate_sha) != (
                candidate.source_sha, candidate.expected_target_sha, candidate.candidate_sha,
            ):
                raise ValueError("The approval does not match the exact source, target and candidate revisions")
            if self._target_head() != candidate.expected_target_sha:
                return self._change(repos, candidate, "stale", reason="The integration target moved or is unavailable")
            return self._change(repos, candidate, "approved", approval_id=approval.id)

    def publish(self, candidate_id: UUID, expected_version: int, *,
                guard: Callable[[UnitOfWork], None] | None = None) -> MergeCandidate:
        with self._db.transaction(self._project) as repos:
            candidate = self._require(repos, candidate_id, expected_version, "approved")
            if repos.local_candidates.get(candidate.id) and not guard:
                raise ValueError("A worker candidate requires a current approval check")
            if guard:
                guard(repos)
            if self._target_head() != candidate.expected_target_sha:
                return self._change(repos, candidate, "stale", reason="The integration target moved or is unavailable")
            if candidate.target_ref != self._owned_target:
                raise GitError("The integration ref has no configured factory ownership")
            self._git.require_publishable(candidate.target_ref)
            candidate = self._change(repos, candidate, "publishing")

        try:
            self._git.publish(candidate.target_ref, candidate.candidate_sha, candidate.expected_target_sha)
        except GitError:
            return self._observe_publication(candidate)
        return self._observe_publication(candidate, confirmed=True)

    def reconcile(self, candidate_id: UUID | None = None) -> tuple[MergeCandidate, ...]:
        """During startup, observe interrupted publications without reapplying refs."""
        with self._db.read(self._project) as repos:
            pending = repos.merge_candidates.listing("publishing")
        return tuple(self._observe_publication(candidate) for candidate in pending
                     if candidate_id is None or candidate.id == candidate_id)

    def _observe_publication(self, candidate: MergeCandidate, *, confirmed: bool = False) -> MergeCandidate:
        with self._db.transaction(self._project) as repos:
            self._require(repos, candidate.id, candidate.version, "publishing")
            target = self._target_head()
            if target == candidate.candidate_sha:
                return self._change(repos, candidate, "published")
            if confirmed:
                return self._change(repos, candidate, "published", reason="The target changed after publication")
            if target == candidate.expected_target_sha:
                return self._change(repos, candidate, "approved", reason="The ref update did not complete")
            return self._change(repos, candidate, "stale", reason="The integration target moved or is unavailable")

    def _target_head(self) -> str | None:
        try:
            return self._git.ref_head(self._target)
        except GitError:
            return None

    def _require(self, repos: UnitOfWork, candidate_id: UUID, version: int, state: CandidateState) -> MergeCandidate:
        candidate = repos.merge_candidates.get(candidate_id)
        if candidate is None or candidate.target_ref != self._target:
            raise ValueError("Unknown merge candidate in this project")
        if candidate.version != version or candidate.state != state:
            raise ValueError("Merge candidate state or version does not match")
        return candidate

    def _change(self, repos: UnitOfWork, candidate: MergeCandidate, state: CandidateState, **fields) -> MergeCandidate:
        updated = MergeCandidate.model_validate({
            **candidate.model_dump(), "state": state, "reason": None, "version": candidate.version + 1, **fields,
        })
        repos.merge_candidates.update(updated, candidate.version)
        self._event(repos, updated)
        return updated

    @staticmethod
    def _event(repos: UnitOfWork, candidate: MergeCandidate) -> None:
        kind = "merge.published" if candidate.state == "published" else "merge.candidate.changed"
        repos.events.append(kind, {
            "candidate_id": str(candidate.id), "state": candidate.state, "source_sha": candidate.source_sha,
            "expected_target_sha": candidate.expected_target_sha, "candidate_sha": candidate.candidate_sha,
            "reason": candidate.reason,
        }, ref=candidate.target_ref, snapshot_id=candidate.candidate_snapshot_id)
