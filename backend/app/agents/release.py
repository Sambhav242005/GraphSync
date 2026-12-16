"""Verify small standalone projects on the exact branch and merge revisions."""

from difflib import unified_diff
import json
import logging
from pathlib import Path
from uuid import UUID, uuid4

from app.capabilities.read_source import ReadSourceArgs, read_source
from app.cognition.redaction import redact_excerpt
from app.contracts.domain import ExecutionState, IntegrationState as Integration, Stage
from app.contracts.ports import CommandResult, VerificationResult
from app.ingestion.git_source import GitSource
from app.knowledge.graph import GraphService
from app.knowledge.graph_types import IndexGraphRequest
from app.knowledge.intake import KnowledgeIntake
from app.knowledge.types import KnowledgeSubmission
from app.projects.service import ProjectService, _committed_snapshot
from app.scheduler import Scheduler
from app.workspace.merge import MergeApproval, MergeQueue

from .dispatch import _exclusive, _owned
from .local import Blocked, check_suite
from .manifests import intent, review_current
from .workflow import approved_lineage
from .project_checks import CheckFailed
from .verification import Trace, VerificationService


def _suite(root, sha, required_test):
    git = GitSource(Path(root))
    entries = git.tree(sha, (), max_bytes=32768)
    if len(entries) > 128 or any(e.mode not in {b"100644", b"100755"} or e.size is None for e in entries):
        raise Blocked("Only small regular-file projects are supported")
    if sum(e.size for e in entries) > 1024 * 1024:
        raise Blocked("Project exceeds the sandbox input limit")
    selected = {}
    for entry in entries:
        path = entry.path.decode()
        if path in {"README.md", "LICENSE", ".gitignore"}:
            continue
        ReadSourceArgs(path=path)
        selected[path] = entry
    tests = [path for path in selected if (path.startswith("test_") and path.endswith(".py"))
             or path.endswith((".test.js", ".test.cjs", ".test.mjs"))]
    if any(path not in tests and (path.endswith("_test.py") or ".spec." in path or path.startswith("test."))
           for path in selected):
        raise Blocked("Unsupported test naming convention. No partial suite will be reported.")
    if required_test not in tests:
        raise Blocked("The planned test is missing from this revision")
    blobs = git.blobs(selected.values())
    files = {name: blobs[entry.oid].decode() for name, entry in selected.items()}
    return check_suite(files, tests), tests


def _report(db, project, snapshot, attempt_id, root, test):
    with db.read(project) as repos:
        attempt = _owned(repos, attempt_id)
        proposal = repos.local_proposals.get(attempt_id)
    if attempt.provider == "codex-repository":
        from .repository import inventory, check as check_repository, digest, visual_evidence
        _, files = inventory(root, snapshot.commit_sha)
        changes = json.loads(proposal.replacement)
        if digest(changes) != proposal.content_hash or any(files.get(p) != v for p, v in changes.items()):
            raise Blocked("The reviewed files changed before verification.")
        # Bind the prior sandbox evidence to the actual Git revision by comparing every input byte.
        from .project_checks import fingerprint, snapshot as build_snapshot
        with db.read(project) as repos:
            evidence = repos.evidence.get(proposal.evidence_id)
            note = repos.notes.get(proposal.snapshot_id, evidence.source_id)
        if not note or note.attempt_id != attempt_id or note.evidence_id != evidence.id:
            raise Blocked("No matching project verification evidence.")
        report = json.loads(note.content)
        if digest(report) != proposal.preview_hash:
            raise Blocked("The saved check report changed.")
        trace = Trace()
        reused = problem = None
        with db.read(project) as repos:
            output = repos.local_outputs.get(attempt_id)
            phase = "branch" if output and output.snapshot_id == snapshot.id else "candidate"
        actual = fingerprint(build_snapshot(root, snapshot.commit_sha))
        tests, checks, code = [], [], 0
        try:
            if (report.get("verification_id") and report["checks"] and all(
                    c.get("inputs") == actual and c["exit_code"] == 0 for c in report["checks"])):
                reused = UUID(report["verification_id"])
                tests, checks = report["tests"], report["checks"]
            else:
                tests, checks = check_repository(files, changes, root=root, sha=snapshot.commit_sha, trace=trace)
                if checks:
                    visual_evidence(db, project, proposal.snapshot_id, root, files, trace, lambda _: None)
            if not checks:
                raise Blocked("No supported test suite found. Manual verification is required.")
        except Blocked as error:
            trace.error(error)
            problem = str(error)
            code = error.code if isinstance(error, CheckFailed) else None
        checked = VerificationService(db).record(
            project, snapshot.id, phase, trace.inputs or (actual if reused else digest(files)), trace,
            attempt_id=attempt.id, reused_from=reused, problem=problem)
        if checked.state == "blocked":
            raise Blocked(problem or "Missing verification evidence.")
        result = {"exit_code": code, "checks": checks, "verification_id": str(checked.id)}
    else:
        result, tests = _suite(root, snapshot.commit_sha, test)
    summary = {"kind": "local_suite", "attempt": str(attempt_id), "commit": snapshot.commit_sha,
               "tests": tests, "result": {k: v for k, v in result.items() if k not in {"stdout", "stderr"}}}
    record = KnowledgeIntake(db, project).ingest(KnowledgeSubmission(
        snapshot_id=snapshot.id, ref=snapshot.ref, kind="log", content=json.dumps(summary, sort_keys=True)))
    if attempt.provider != "codex-repository":
        print(json.dumps({**summary, "evidence": str(record.evidence.id)}))
    check = CommandResult(state="timed_out" if result["exit_code"] == 124 else "exited",
                          exit_code=result["exit_code"], artifact_ids=(record.evidence.id,))
    return VerificationResult(snapshot_id=snapshot.id, checks=(check,))


def _load(db, project, attempt_id):
    with db.read(project) as repos:
        attempt = _owned(repos, attempt_id)
        output = repos.local_outputs.get(attempt.id)
        if not output or attempt.state != ExecutionState.COMPLETED:
            raise Blocked("No approved branch for this attempt")
        task = repos.tasks.get(attempt.task_id)
        latest = max(repos.attempts.for_task(task.id), key=lambda item: (item.created_at, item.id))
        if latest.id != attempt.id:
            raise Blocked("Superseded attempt")
        return (repos.projects.get(), task, repos.snapshots.get(output.snapshot_id),
                repos.local_proposals.get(attempt.id))


def _current(root, source):
    if GitSource(Path(root)).ref_head(source.ref) != source.commit_sha:
        raise Blocked("The reviewed branch moved")


def verify(db, project, attempt_id, *, expected=None):
    _, task, _, _ = _load(db, project, attempt_id)
    with _exclusive(db, task.id):
        repo, task, source, proposal = _load(db, project, attempt_id)
        if expected is not None and task != expected:
            raise Blocked("Task changed before verification.")
        if (task.stage, task.execution_state) != (Stage.TEST, ExecutionState.READY):
            raise Blocked("This task is not ready for verification")
        _current(repo.repo_root, source)
        report = _report(db, project, source, attempt_id, repo.repo_root, proposal.test_path)
        _current(repo.repo_root, source)
        return Scheduler(db).record_verification(project, task.id, report, expected_version=task.version)


class CandidateMismatch(Blocked):
    """Git combined changes beyond the approved file contents."""


def _diff(db, repo, proposal, candidate):
    with db.read(repo.id) as repos:
        repository = _owned(repos, proposal.attempt_id).provider == "codex-repository"
        if not repository:
            path = repos.evidence.get(proposal.source_id).span.path
    git = GitSource(Path(repo.repo_root))
    changes = git.changes(candidate.expected_target_sha, candidate.candidate_sha, max_bytes=8192)
    if repository:
        from .repository import inventory, diff, digest
        updates = json.loads(proposal.replacement)
        if (digest(updates) != proposal.content_hash or any(c.status not in {"A", "M"} for c in changes)
                or {c.path.decode() for c in changes} != set(updates)):
            raise CandidateMismatch("The candidate file list changed.")
        _, before = inventory(repo.repo_root, candidate.expected_target_sha)
        _, after = inventory(repo.repo_root, candidate.candidate_sha)
        if any(after.get(p) != text for p, text in updates.items()):
            raise CandidateMismatch("The candidate differs from the reviewed proposal.")
        return diff(before, updates).splitlines()
    if len(changes) != 1 or changes[0].status != "M" or changes[0].path != path.encode():
        raise Blocked("Candidate must modify only the reviewed file")
    before, after = [read_source(repo.repo_root, sha, path, 65536).text
                     for sha in (candidate.expected_target_sha, candidate.candidate_sha)]
    if any(redact_excerpt(text)[1] for text in (before, after)):
        raise Blocked("Sensitive candidate cannot be displayed")
    patch = list(unified_diff(before.splitlines(True), after.splitlines(True), fromfile=path, tofile=path, lineterm=""))
    if not patch:
        raise Blocked("Candidate has no reviewable text change")
    return patch


def _transition(db, task, candidate, state, reason=None):
    return Scheduler(db).record_integration(task.project_id, task.id, state, candidate.id,
                                            expected_version=task.version, reason=reason)


def _queue(db, repo, owned=None):
    return MergeQueue(db, repo.id, db.path.parent / "merge" / str(repo.id), owned_integration_ref=owned)


def _checked_target(repos, task, attempt, target):
    if attempt.provider != "codex-repository":
        return
    base = repos.snapshots.get(attempt.snapshot_id)
    if base.ref != task.target_ref:
        raise Blocked("The original task branch does not match the merge target.")
    approved_lineage(repos, task.target_ref, base.commit_sha, target)
    if base.commit_sha != target:
        head = _committed_snapshot(task.project_id, task.target_ref, target)
        _, previous = intent(repos, base, task)
        _, active = intent(repos, head, task)
        if {f.id for f in active} - {f.id for f in previous}:
            raise Blocked("The new target has additional requirements. Start a new task on that revision.")


def candidate_for(db, project, attempt_id, *, expected=None, target_sha=None):
    _, task, _, _ = _load(db, project, attempt_id)
    with _exclusive(db, task.id):
        repo, task, source, proposal = _load(db, project, attempt_id)
        if expected is not None and task != expected:
            raise Blocked("Task changed before integration.")
        if (task.stage, task.execution_state) != (Stage.OPTIMIZE, ExecutionState.COMPLETED):
            raise Blocked("Verify the branch first")
        if task.target_ref != repo.integration_ref:
            raise Blocked("Feature-branch inputs require separate integration review")
        if not repo.integration_ref.startswith("refs/heads/factory/integration/"):
            raise Blocked("Local publication requires a dedicated factory integration ref")
        _current(repo.repo_root, source)
        queue = _queue(db, repo)
        target = GitSource(Path(repo.repo_root)).ref_head(repo.integration_ref)
        if target_sha is not None and target_sha != target:
            raise Blocked("Integration target changed. Refresh branches.")
        with db.read(project) as repos:
            _checked_target(repos, task, repos.attempts.get(attempt_id), target)
            link = repos.local_candidates.latest(attempt_id)
            candidate = repos.merge_candidates.get(link.candidate_id) if link else None
        if task.integration_state not in {Integration.PENDING, Integration.BLOCKED}:
            if not candidate:
                raise Blocked("No candidate associated with this task")
            if candidate.expected_target_sha != target and candidate.state in {"checking", "verified", "approved"}:
                candidate = queue.supersede(candidate)
                task = _transition(db, task, candidate, Integration.BLOCKED, candidate.reason)
        if task.integration_state in {Integration.PENDING, Integration.BLOCKED}:
            candidate = queue.prepare(source.id, target)
            task = _transition(db, task, candidate, Integration.PROPOSED)
        if candidate.state in {"blocked", "stale"}:
            _transition(db, task, candidate, Integration.BLOCKED, candidate.reason)
            return candidate
        if task.integration_state == Integration.PROPOSED:
            task = _transition(db, task, candidate, Integration.CHECKING)
        if candidate.state == "checking":
            try:
                _diff(db, repo, proposal, candidate)
            except CandidateMismatch:
                candidate = queue.block_unreviewed(candidate.id, candidate.version)
            else:
                with db.read(project) as repos:
                    scope = repos.snapshots.get(candidate.candidate_snapshot_id)
                report = _report(db, project, scope, attempt_id, repo.repo_root, proposal.test_path)
                candidate = queue.record_checks(candidate.id, candidate.version, report)
        if task.integration_state == Integration.CHECKING:
            if candidate.state == "verified":
                _transition(db, task, candidate, Integration.VERIFIED)
            else:
                _transition(db, task, candidate, Integration.BLOCKED, candidate.reason or "Candidate unavailable")
        return candidate


def publish(db, project, candidate_id, owned_ref, confirm, *, expected=None):
    with db.read(project) as repos:
        link = repos.local_candidates.get(candidate_id)
        if not link or repos.local_candidates.latest(link.attempt_id) != link:
            raise Blocked("Unknown or superseded local candidate")
    _, task, _, _ = _load(db, project, link.attempt_id)
    with _exclusive(db, task.id):
        repo, task, source, proposal = _load(db, project, link.attempt_id)
        if expected is not None and task != expected:
            raise Blocked("Task changed before publication.")
        if owned_ref != repo.integration_ref or not owned_ref.startswith("refs/heads/factory/integration/"):
            raise Blocked("An explicit factory-owned target is required")
        queue = _queue(db, repo, owned_ref)
        with db.read(project) as repos:
            candidate = repos.merge_candidates.get(candidate_id)
        if candidate.state == "publishing":
            candidate, = queue.reconcile(candidate_id)
            if candidate.state == "stale":
                _transition(db, task, candidate, Integration.BLOCKED, candidate.reason)
                return candidate
        if (task.integration_state != Integration.VERIFIED or candidate.source_snapshot_id != source.id
                or candidate.state not in {"verified", "approved", "published"}):
            raise Blocked("The candidate is not ready for publication")
        if candidate.state != "published":
            _current(repo.repo_root, source)
            patch = _diff(db, repo, proposal, candidate)
            if expected is None:  # Interactive CLI only. Never print the diff in API logs.
                print(candidate.model_dump_json())
                for line in patch:
                    print(json.dumps(line)[1:-1])
            if not confirm(candidate.candidate_sha):
                return candidate
            _current(repo.repo_root, source)
            def guard(repos):
                if repos.tasks.get(task.id) != task or repos.local_candidates.latest(link.attempt_id) != link:
                    raise Blocked("The approved task or candidate changed.")
                if repos.workers.pending_input(owned_ref, task.id):
                    raise Blocked("Finish or dismiss the other active workers and review their proposals before merging.")
                attempt = repos.attempts.get(link.attempt_id)
                _checked_target(repos, task, attempt, candidate.expected_target_sha)
                if attempt.context_manifest_id:
                    receipt = repos.contexts.get(attempt.context_manifest_id)
                    if not receipt or receipt.attempt_id != attempt.id:
                        raise Blocked("Worker evidence is missing. Start a new task before integration.")
                    review_current(repos, repos.snapshots.get(attempt.snapshot_id), task, receipt.intent_revision)

            with db.read(project) as repos:
                guard(repos)
            if candidate.state == "verified":
                approval = MergeApproval(uuid4(), candidate.id, source.commit_sha, candidate.expected_target_sha,
                                         candidate.candidate_sha)
                candidate = queue.approve(approval, candidate.version)
            if candidate.state == "approved":
                candidate = queue.publish(candidate.id, candidate.version, guard=guard)
        if candidate.state == "published":
            _transition(db, task, candidate, Integration.MERGED)
            # Publication is already durable. A recoverable index failure must not retry the merge.
            head = _committed_snapshot(project, owned_ref, candidate.candidate_sha)
            try:
                GraphService(db, ProjectService(db)).publish_workspace(project, IndexGraphRequest(
                    snapshot_id=head.id, ref=head.ref, commit_sha=head.commit_sha,
                ))
            except Exception as error:
                logging.getLogger(__name__).warning(
                    "Index pending for merged snapshot %s (%s)", head.id, type(error).__name__,
                )
        elif candidate.state == "stale":
            _transition(db, task, candidate, Integration.BLOCKED, candidate.reason)
        return candidate
