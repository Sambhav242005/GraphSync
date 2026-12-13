"""Local operator workflow. No HTTP endpoint or model-controlled commands."""

import argparse
from http.client import HTTPException
import json
import os
from pathlib import Path, PurePosixPath
import sqlite3
from subprocess import SubprocessError
import sys
from uuid import UUID

from app.capabilities.read_source import ReadSourceArgs, read_source
from app.cognition.redaction import redact_excerpt
from app.db import Database
from app.knowledge.edit_branch import GraphEditBranchService, GraphEditCommitRequest
from app.knowledge.graph import GraphService
from app.knowledge.graph_types import IndexGraphRequest
from app.knowledge.intake import KnowledgeIntake
from app.knowledge.types import KnowledgeSubmission
from app.knowledge.source_edit import GraphEditPreviewRequest, GraphSourceService
from app.projects.service import ProjectError, ProjectService
from app.scheduler import Scheduler

from .local import Blocked, check, propose, validate_pair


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
                scope = repos.snapshots.get(UUID(row["integration_snapshot_id"]))
                if scope and task.target_ref == scope.ref:
                    return task, IndexGraphRequest(snapshot_id=scope.id, ref=scope.ref, commit_sha=scope.commit_sha)
    raise Blocked("Requires an approved task on the run's integration snapshot")


def review(db, project, task_id, path, symbol, test_path, model, confirm):
    task, scope = ready(db, project, task_id)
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
    answer = propose(model, task.title, task.acceptance, excerpt.text)
    draft = GraphEditPreviewRequest(**scope.model_dump(), evidence_id=proof.id,
                                   expected_content_hash=proof.content_hash, replacement=answer.replacement)
    prepared = sources.prepare_edit(project, draft)
    preview = prepared.preview
    if not preview.syntax.valid or prepared.updated == prepared.original:
        raise Blocked("Invalid syntax or unchanged proposal")
    if ready(db, project, task_id) != (task, scope):
        raise Blocked("Task changed during generation")
    sources.assert_current(project, scope, preview.scope)
    result = check(module.name, prepared.updated, test.name, test_text)
    summary = dict(kind="local_proposal_check", project=str(project), task=str(task_id), model=model,
                   **scope.model_dump(mode="json"), preview_hash=preview.preview_hash,
                   check={k: v for k, v in result.items() if k not in {"stdout", "stderr"}})
    # Retain hashes and outcome only. Test output is untrusted and may contain source text.
    record = KnowledgeIntake(db, project).ingest(KnowledgeSubmission(
        snapshot_id=scope.snapshot_id, ref=scope.ref, kind="log", task_id=task_id,
        content=json.dumps(summary, sort_keys=True)))
    print(json.dumps(dict(**summary, evidence_id=str(record.evidence.id)), ensure_ascii=True), flush=True)
    for stream in ("stdout", "stderr"):
        if result.get(stream):
            print(json.dumps({stream: result[stream]}, ensure_ascii=True))
    if result["exit_code"] != 0:
        raise Blocked("Isolated check failed")
    # Escape terminal controls and bidi characters in untrusted diffs.
    for line in preview.patch.split("\n"):
        print(json.dumps(line, ensure_ascii=True)[1:-1])
    if not confirm(preview.preview_hash):
        return None
    if ready(db, project, task_id) != (task, scope):
        raise Blocked("Task changed during review")
    request = GraphEditCommitRequest(**draft.model_dump(), expected_preview_hash=preview.preview_hash, approve=True)
    return GraphEditBranchService(db, graph).commit(project, request)


def confirm(digest):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return False
    return input(f"Create local branch? Type {digest[:12]} to approve this diff, Enter to skip: ") == digest[:12]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=os.environ.get("GRAPHSYNC_DB_PATH") or
                        Path(__file__).resolve().parents[3] / ".graphsync" / "factory.sqlite3")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list")
    command = sub.add_parser("review")
    command.add_argument("project", type=UUID)
    command.add_argument("task", type=UUID)
    command.add_argument("path")
    command.add_argument("symbol")
    command.add_argument("test")
    command.add_argument("--model", default="ministral-3:3b")
    args = parser.parse_args()
    if not args.db.is_file():
        raise Blocked("Open the local workspace first or specify --db")
    db = Database(args.db)
    if args.action == "list":
        for project in ProjectService(db).projects():
            for task in Scheduler(db).ready(project.id):
                if task.run_id:
                    print(json.dumps(dict(project=str(project.id), task=str(task.id), ref=task.target_ref,
                                          title=redact_excerpt(task.title)[0], paths=task.planned_paths)))
        return
    result = review(db, args.project, args.task, args.path, args.symbol, args.test, args.model, confirm)
    print(result.model_dump_json() if result else "No branch created.")


if __name__ == "__main__":
    try:
        main()
    except (Blocked, ProjectError) as exc:
        sys.exit(str(exc))
    except (ValueError, OSError, HTTPException, SubprocessError, sqlite3.Error, EOFError) as exc:
        sys.exit(f"Review stopped ({type(exc).__name__}). Check workspace, local model and Docker availability.")
