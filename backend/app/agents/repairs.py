"""Bounded continuation of the same task after verification of a reviewed output."""

from dataclasses import dataclass
import json
import re
from time import time
from uuid import UUID

from app.db.verification import VerificationRun
from app.projects.service import ProjectService
from app.scheduler.service import enqueue_repair

from .access import pending_problem
from .context import safe_text
from .manifests import review_current
from .dispatch import _exclusive
from .local import Blocked
from .workflow import approved_lineage


def _assertion_summary(tail):
    """Use only complete pytest summaries with self-contained failure evidence."""
    lines = tail.strip().splitlines()
    if not lines or not re.fullmatch(r"=+", lines[0]):
        return None
    count = re.fullmatch(r"(\d+) failed(?:, \d+ (?:passed|skipped|xfailed|warnings?))* in [\d.]+s", lines[-1])
    if not count:
        return None
    groups = {}
    blocks = re.split(r"(?m)^FAILED ", "\n".join(lines[1:-1]))
    if blocks[0].strip() or len(blocks) != int(count[1]) + 1:
        return None
    for block in blocks[1:]:
        node, sep, reason = block.strip().partition(" - ")
        if not sep or "::" not in node or "\n" in node:
            return None
        detail, diff, _ = reason.partition("\n  Full diff:\n")
        # A concrete index mismatch carries both values. Without it the full
        # diff may be the only way to recover an abbreviated assertion.
        if diff and not re.search(r"(?m)^  At index \d+ diff: .+ != .+$", detail):
            return None
        if not detail.startswith(("Failed: ", "AssertionError: ")):
            return None
        if not diff and "..." in detail:
            return None
        groups.setdefault(detail.rstrip(), []).append(node)
    return "\n".join("FAILED " + ", ".join(nodes) + " - " + reason
                     for reason, nodes in groups.items())


def compact_failure(diagnostic):
    """Keep test IDs and actionable details even if pytest's traceback was clipped."""
    main, header, tail = diagnostic.partition(" short test summary info ")
    if (header and re.search(r"(?:^|\n)=+\Z", main)
            and (summary := _assertion_summary(tail)) and len(summary) < len(diagnostic)):
        return summary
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
    from .repository import _policy, digest

    project = task.project_id
    with _exclusive(db, task.id), db.transaction(project) as repos:
        attempt = repos.attempts.latest(task.id)
        note = getattr(scope, "repair_feedback", None)
        if (repos.tasks.get(task.id) != task or not attempt or attempt.id != previous
                or task.target_ref != scope.ref or task.harness != "codex"
                or (note is None and task.execution_state != "failed" and task.integration_state != "blocked")):
            raise Blocked("Select the latest failed branch or blocked merge for this task.")
        issue = _issue(repos, attempt)
        preview = None
        if note is not None:
            preview = scope.preview_hash
            if (not preview or task.execution_state != "paused" or not note.strip() or not safe_text(note)):
                raise Blocked("Review the proposal and provide a failure without sensitive values.")
        elif not issue:
            raise Blocked("No failed checks or conflicting candidate for this attempt.")
        version = _policy(repos, task)
        head = ProjectService(db)._board_snapshot(
            repos, repos.projects.get(), scope.snapshot_id, scope.ref, scope.commit_sha)
        base = repos.snapshots.get(attempt.snapshot_id)
        if base.ref != head.ref:
            raise Blocked("Repair requires the original task branch.")
        if base.id != head.id or base.ref.startswith("refs/heads/factory/integration/"):
            approved_lineage(repos, head.ref, base.commit_sha, head.commit_sha)
        # A moved target or merge conflict needs a clean implementation on the new input.
        parked = repos.workers.load(attempt.id, review=True) if base.id == head.id else None
        if parked and issue and issue.candidate:
            parked = None
        if note is not None and not parked:
            raise Blocked("No matching resumable proposal at this revision.")
        if parked:
            proposal = repos.local_proposals.get(attempt.id)
            if (not proposal or parked["review_hash"] != proposal.preview_hash
                    or (preview and preview != proposal.preview_hash)
                    or parked["thread"] != attempt.session_id or parked["policy"] != version
                    or pending_problem(repos, attempt.id, time())):
                raise Blocked("The reviewed session expired or changed. Start a new attempt.")
            review_current(repos, base, task, parked["intent"])
        updated = enqueue_repair(repos, task, attempt, review_hash=preview, evidence={
            "verification_id": str(issue.run.id) if issue and issue.run else None,
            "candidate_id": str(issue.candidate) if issue and issue.candidate else None,
            "reviewed_target_sha": head.commit_sha,
            "review_hash": preview, "feedback_hash": digest(note) if note else None,
        })
        if parked:
            entry = next(item for item in repos.workers.queue() if item.task_id == task.id)
            parked.update(version=updated.version, ticket=str(entry.ticket),
                          feedback=note.strip() if note else _diagnostic(repos, issue))
            repos.workers.save(attempt, parked)
        return updated


def restore_candidate(repos, task, attempt, saved):
    """Read the exact checked edits locally. A new attempt must issue its own grant."""
    from .repository import digest

    previous = repos.attempts.get(UUID(saved["followup"]))
    proposal = repos.local_proposals.get(previous.id) if previous else None
    if (not proposal or proposal.preview_hash != saved["preview"]
            or previous.task_id != task.id or previous.run_id != attempt.run_id
            or previous.snapshot_id != attempt.snapshot_id or previous.session_id != saved["thread"]
            or previous.state not in ("failed", "completed") or pending_problem(repos, previous.id, time())
            or saved["requirements"] != digest([task.title, task.acceptance, task.planned_paths])):
        raise Blocked("The original checked candidate is no longer available for this repair.")
    review_current(repos, repos.snapshots.get(previous.snapshot_id), task, saved["intent"])
    changes = json.loads(proposal.replacement)
    if digest(changes) != proposal.content_hash or proposal.content_hash != saved["content"]:
        raise Blocked("The checked candidate changed before repair.")
    return changes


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
        message += " " + _diagnostic(repos, issue)
        return message if safe_text(message) else issue.reason


def _diagnostic(repos, issue):
    message = ""
    if issue.run:
        failed = next((s for s in issue.run.steps if s.kind != "preview" and s.exit_code not in (0, None)), None)
        if failed:
            message += f" Failed check: {failed.label}. Exit code {failed.exit_code}."
            artifact = repos.verification.artifact(issue.run, failed.artifact_id) if failed.artifact_id else None
            if artifact and artifact[0] == "log":
                excerpt = compact_failure(artifact[1].decode(errors="replace")[-3000:])[-1800:]
                # Even a masked credential assignment can match the secret detector.
                # Retain only independent, already-redacted safe lines.
                diagnostic = "\n".join(line for line in excerpt.splitlines() if safe_text(line))
                if diagnostic:
                    message += "\nUntrusted diagnostic from the previous check:\n" + diagnostic
    return message.strip() if message.strip() and safe_text(message) else issue.reason
