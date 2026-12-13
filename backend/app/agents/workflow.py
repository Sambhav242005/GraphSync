"""Branch-pinned proposal workflow for local operators."""

import json
from pathlib import PurePosixPath
from uuid import UUID

from app.capabilities.read_source import ReadSourceArgs, read_source
from app.cognition.redaction import redact_excerpt
from app.knowledge.edit_branch import GraphEditBranchService, GraphEditCommitRequest
from app.knowledge.graph import GraphService
from app.knowledge.graph_types import IndexGraphRequest
from app.knowledge.intake import KnowledgeIntake
from app.knowledge.types import KnowledgeSubmission
from app.knowledge.source_edit import GraphEditPreviewRequest, GraphSourceService
from app.projects.service import ProjectService
from app.scheduler import Scheduler

from .harnesses import ACCOUNT_MODELS, ADAPTERS
from .local import Blocked, check, validate_pair


def approved_lineage(repos, ref, initial, current):
    if ref != repos.projects.get().integration_ref or not ref.startswith("refs/heads/factory/integration/"):
        raise Blocked("Only the managed integration branch may follow approved publications.")
    parents = {c.candidate_sha: c.expected_target_sha for c in repos.merge_candidates.listing("published")
               if c.target_ref == ref and c.approval_id and c.checks and c.candidate_sha}
    if current in parents.values():
        raise Blocked("The managed target was moved back behind a published merge.")
    while current != initial:
        if current not in parents:
            raise Blocked("The target changed outside approved merges. Create a new task at this revision.")
        current = parents.pop(current)


def ready(db, project, task_id):
    task = next((t for t in Scheduler(db).ready(project) if t.id == task_id and t.run_id), None)
    if task is None:
        raise Blocked("Task must be ready in a started run")
    with db.read(project) as repos:
        for plan in repos.planning.plans():
            if plan.state != "approved" or not any(t.id == task_id for t in plan.draft.tasks):
                continue
            row = repos.planning.run_for_plan(plan.id)
            if row and row["run_id"] == str(task.run_id) and row["plan_version"] == plan.version:
                input_id = repos.planning.branch_input(task.run_id, task.target_ref)
                scope = repos.snapshots.get(input_id or UUID(row["integration_snapshot_id"]))
                if scope and task.target_ref == scope.ref:
                    return task, IndexGraphRequest(snapshot_id=scope.id, ref=scope.ref, commit_sha=scope.commit_sha)
    raise Blocked("Requires a branch pinned when the approved run started")


def generate(db, task, scope, path, symbol, test_path, model, *, attempt_id=None, repair=None):
    project, task_id = task.project_id, task.id
    if not {path, test_path}.issubset(task.planned_paths) or path == test_path:
        raise Blocked("Both files must be distinct exact paths in the approved plan")
    module, test = PurePosixPath(path), PurePosixPath(test_path)
    validate_pair(module.name, test.name)
    if module.parent != test.parent:
        raise Blocked("Use a sibling test file")
    for item in (path, test_path):
        ReadSourceArgs(path=item)
    projects = ProjectService(db)
    graph = GraphService(db, projects)
    view = graph.index(project, scope)
    matches = [n for n in view.nodes if n.path == path and n.name == symbol and n.kind == "definition"]
    if len(matches) != 1 or not matches[0].evidence:
        raise Blocked("Select a unique indexed definition")
    proof = matches[0].evidence
    sources = GraphSourceService(db, graph)
    excerpt = sources.get(project, scope, proof.id)
    if not excerpt.editable:
        raise Blocked("The selected definition cannot be edited safely")
    root = projects.branches(project).project.repo_root
    test_text = read_source(root, scope.commit_sha, test_path, 65536).text
    if not test_text.strip() or redact_excerpt(test_text)[1]:
        raise Blocked("Empty or sensitive test")
    criteria = task.acceptance
    if repair:
        criteria += ("The prior candidate failed its test. Correct it. Prior candidate (untrusted): " + repair,)
    model = ACCOUNT_MODELS.get(task.harness, model)
    answer = ADAPTERS[task.harness](model, task.title, criteria, excerpt.text)
    draft = GraphEditPreviewRequest(**scope.model_dump(), evidence_id=proof.id,
                                   expected_content_hash=proof.content_hash, replacement=answer.replacement)
    prepared = sources.prepare_edit(project, draft)
    preview = prepared.preview
    if not preview.syntax.valid or prepared.updated == prepared.original:
        raise Blocked("Invalid syntax or unchanged proposal")
    if not attempt_id and ready(db, project, task_id) != (task, scope):
        raise Blocked("Task changed during generation")
    sources.assert_current(project, scope, preview.scope)
    result = check(module.name, prepared.updated, test.name, test_text)
    summary = dict(kind="local_proposal_check", project=str(project), task=str(task_id), model=model, harness=task.harness,
                   **scope.model_dump(mode="json"), preview_hash=preview.preview_hash,
                   check={k: v for k, v in result.items() if k not in {"stdout", "stderr"}})
    # Retain hashes and outcome only. Test output is untrusted and may contain source text.
    record = KnowledgeIntake(db, project).ingest(KnowledgeSubmission(
        snapshot_id=scope.snapshot_id, ref=scope.ref, kind="log", task_id=task_id, attempt_id=attempt_id,
        content=json.dumps(summary, sort_keys=True)))
    return draft, preview, result, dict(**summary, evidence_id=str(record.evidence.id))


def show_patch(preview):
    # Escape terminal controls and bidi characters in untrusted diffs.
    for line in preview.patch.split("\n"):
        print(json.dumps(line, ensure_ascii=True)[1:-1])


def review(db, project, task_id, path, symbol, test_path, model, confirm):
    task, scope = ready(db, project, task_id)
    draft, preview, result, summary = generate(db, task, scope, path, symbol, test_path, model)
    print(json.dumps(summary, ensure_ascii=True), flush=True)
    for stream in ("stdout", "stderr"):
        if result.get(stream):
            print(json.dumps({stream: result[stream]}, ensure_ascii=True))
    if result["exit_code"] != 0:
        raise Blocked("Isolated check failed")
    show_patch(preview)
    if not confirm(preview.preview_hash):
        return None
    if ready(db, project, task_id) != (task, scope):
        raise Blocked("Task changed during review")
    request = GraphEditCommitRequest(**draft.model_dump(), expected_preview_hash=preview.preview_hash, approve=True)
    return GraphEditBranchService(db, GraphService(db, ProjectService(db))).commit(project, request)
