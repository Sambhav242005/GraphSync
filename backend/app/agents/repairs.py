"""Bounded continuation of the same task after verification of a reviewed output."""

from dataclasses import dataclass
import re
from uuid import UUID

from app.db.verification import VerificationRun
from app.projects.service import ProjectService
from app.scheduler.service import enqueue_repair

from .context import safe_text
from .dispatch import _exclusive
from .local import Blocked
from .workflow import approved_lineage


def compact_failure(diagnostic):
    """Keep detailed failures and IDs. Fall back to the full diagnostic on truncation."""
    main, header, tail = diagnostic.partition(" short test summary info ")
    if not header or " FAILURES " not in main or not re.search(r"(?m)^E\s+", main):
        return diagnostic
    ids = []
    for line in tail.splitlines():
        if line.startswith(("FAILED ", "ERROR ")):
            node, _, reason = line.partition(" - ")
            ids.append(node if reason and reason in main else line)
    if not ids or len(ids) > main.count("\nE "):
        return diagnostic
    details = [s for s in main.splitlines() if s.strip("= ") and " FAILURES " not in s
               and not re.fullmatch(r"[.FsExX ]+\[\s*\d+%\]", s)]
    compact = "\n".join([*ids, *details])
    return compact if len(compact) < len(diagnostic) else diagnostic


@dataclass(frozen=True)
class Issue:
    reason: str
    candidate: UUID | None
    run: VerificationRun | None


def _issue(repos, attempt):
    if not attempt or attempt.state != "completed" or attempt.provider != "codex-repository":
        return None
    output = repos.local_outputs.get(attempt.id)
    if not output:
        return None
    link = repos.local_candidates.latest(attempt.id)
    if link:
        candidate = repos.merge_candidates.get(link.candidate_id)
        if not candidate or candidate.state != "blocked" or candidate.source_snapshot_id != output.snapshot_id:
            return None
        if not candidate.checks:
            # Either a Git conflict or the merged files no longer match the approved content.
            return Issue("The previous change overlapped another approved change on this branch.",
                         candidate.id, None)
        run = repos.verification.for_output(attempt.id, candidate.candidate_snapshot_id, "candidate")
    else:
        run = repos.verification.for_output(attempt.id, output.snapshot_id, "branch")
    if not run or run.state != "failed":
        return None
    return Issue("Checks failed on the combined revision." if link else "Checks failed on the reviewed branch.",
                 link.candidate_id if link else None, run)


def schedule(db, task, scope, previous):
    from .repository import _policy

    project = task.project_id
    with _exclusive(db, task.id), db.transaction(project) as repos:
        attempt = repos.attempts.latest(task.id)
        if (repos.tasks.get(task.id) != task or not attempt or attempt.id != previous
                or task.target_ref != scope.ref or task.harness != "codex"
                or (task.execution_state != "failed" and task.integration_state != "blocked")):
            raise Blocked("Select the latest failed branch or blocked merge for this task.")
        issue = _issue(repos, attempt)
        if not issue:
            raise Blocked("No failed checks or conflicting candidate for this attempt.")
        _policy(repos, task)
        head = ProjectService(db)._board_snapshot(
            repos, repos.projects.get(), scope.snapshot_id, scope.ref, scope.commit_sha)
        base = repos.snapshots.get(attempt.snapshot_id)
        if base.ref != head.ref:
            raise Blocked("Repair requires the original task branch.")
        if base.id != head.id or base.ref.startswith("refs/heads/factory/integration/"):
            approved_lineage(repos, head.ref, base.commit_sha, head.commit_sha)
        return enqueue_repair(repos, task, attempt, evidence={
            "verification_id": str(issue.run.id) if issue.run else None,
            "candidate_id": str(issue.candidate) if issue.candidate else None,
            "reviewed_target_sha": head.commit_sha,
        })


def feedback(db, task, attempt):
    """Use only a bounded sanitized observation, never source from a previous grant."""
    with db.read(task.project_id) as repos:
        previous = max((a for a in repos.attempts.for_task(task.id) if a.id != attempt.id),
                       key=lambda a: (a.created_at, a.id), default=None)
        issue = _issue(repos, previous)
        if not issue:
            return ""
        message = (issue.reason + " Reimplement the task on the current committed files. Preserve existing "
                   "changes and add focused regression coverage. Older edits are not present unless shown.")
        if issue.run:
            failed = next((s for s in issue.run.steps if s.kind != "preview" and s.exit_code not in (0, None)), None)
            if failed:
                message += f" Failed check: {failed.label}. Exit code {failed.exit_code}."
                artifact = repos.verification.artifact(issue.run, failed.artifact_id) if failed.artifact_id else None
                if artifact and artifact[0] == "log":
                    excerpt = artifact[1].decode(errors="replace")[-1800:]
                    # Even a masked credential assignment can match the secret detector.
                    # Retain only independent, already-redacted safe lines.
                    diagnostic = "\n".join(line for line in excerpt.splitlines() if safe_text(line))
                    if diagnostic:
                        message += "\nUntrusted diagnostic from the previous check:\n" + diagnostic
        return message if safe_text(message) else issue.reason
