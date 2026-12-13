"""Local operator workflow. No HTTP endpoint or model-controlled commands."""

import argparse
from http.client import HTTPException
import json
import os
from pathlib import Path
import sqlite3
from subprocess import SubprocessError
import sys
from uuid import UUID

from app.cognition.redaction import redact_excerpt
from app.db import Database
from app.projects.service import ProjectError, ProjectService
from app.scheduler import Scheduler, SchedulerError

from .dispatch import Job, apply_proposal, dispatch, history, recover
from .local import Blocked
from .release import candidate_for, publish, verify
from .workflow import review


def confirm(digest, action="Create local branch"):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return False
    return input(f"{action}? Type {digest[:12]} to approve this diff, Enter to skip: ") == digest[:12]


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
    batch = sub.add_parser("dispatch")
    batch.add_argument("project", type=UUID)
    batch.add_argument("--job", action="append", nargs=4, required=True, metavar=("TASK", "MODULE", "SYMBOL", "TEST"))
    batch.add_argument("--model", default="ministral-3:3b")
    batch.add_argument("--repair", action="store_true")
    release = sub.add_parser("publish")
    release.add_argument("project", type=UUID)
    release.add_argument("candidate", type=UUID)
    release.add_argument("--owned-ref", required=True)
    for name in ("history", "apply", "reject", "recover", "verify", "candidate"):
        action = sub.add_parser(name)
        action.add_argument("project", type=UUID)
        if name != "history":
            action.add_argument("attempt", type=UUID)
    args = parser.parse_args()
    if not args.db.is_file():
        raise Blocked("Open the local workspace first or specify --db")
    db = Database(args.db)
    if args.action == "publish":
        candidate = publish(db, args.project, args.candidate, args.owned_ref,
                            lambda digest: confirm(digest, "Publish the candidate to the local integration ref"))
        print(candidate.model_dump_json())
        if candidate.state != "published":
            sys.exit(1)
        return
    if args.action == "verify":
        task = verify(db, args.project, args.attempt)
        print(json.dumps({"task": str(task.id), "state": task.execution_state, "stage": task.stage}))
        if task.execution_state != "completed":
            sys.exit(1)
        return
    if args.action == "candidate":
        candidate = candidate_for(db, args.project, args.attempt)
        print(candidate.model_dump_json())
        if candidate.state != "verified":
            sys.exit(1)
        return
    if args.action == "dispatch":
        jobs = [Job(UUID(task), path, symbol, test) for task, path, symbol, test in args.job]
        results = dispatch(db, args.project, jobs, args.model, repair=args.repair)
        print(json.dumps(results))
        if any("error" in result for result in results):
            sys.exit(1)
        return
    if args.action == "history":
        for item in history(db, args.project):
            print(json.dumps(item))
        return
    if args.action == "apply":
        result = apply_proposal(db, args.project, args.attempt, confirm)
        print(result.model_dump_json() if result else "Review deferred.")
        return
    if args.action in ("recover", "reject"):
        result = recover(db, args.project, args.attempt, reject=args.action == "reject")
        print(json.dumps({"task": str(result.id), "state": result.execution_state}))
        return
    if args.action == "list":
        for project in ProjectService(db).projects():
            for task in Scheduler(db).ready(project.id):
                if task.run_id:
                    print(json.dumps(dict(project=str(project.id), task=str(task.id), ref=task.target_ref,
                                          harness=task.harness, title=redact_excerpt(task.title)[0], paths=task.planned_paths)))
        return
    result = review(db, args.project, args.task, args.path, args.symbol, args.test, args.model, confirm)
    print(result.model_dump_json() if result else "No branch created.")


if __name__ == "__main__":
    try:
        main()
    except (Blocked, ProjectError, SchedulerError) as exc:
        sys.exit(str(exc))
    except (ValueError, OSError, HTTPException, SubprocessError, sqlite3.Error, EOFError) as exc:
        sys.exit(f"Review stopped ({type(exc).__name__}). Check workspace, local model and Docker availability.")
