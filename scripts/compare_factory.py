#!/usr/bin/env python3
"""Reproducible offline comparison of one bounded local task.

Run with:  uv run --project backend python scripts/compare_factory.py

The same brief, fixture repository, acceptance checks and limits are used twice:
once with direct local tools and once through the GraphSync factory services.
Every worker and model is an injected offline adapter. This script makes no
network request, launches no Codex process and calls no hosted model. All token
counts are explicitly labeled fixture bookkeeping, never provider-reported usage.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from uuid import uuid4, uuid5

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.capabilities import CapabilityGateway  # noqa: E402
from app.contracts.domain import ExecutionState as Execution  # noqa: E402
from app.contracts.domain import IntegrationState as Integration, Snapshot  # noqa: E402
from app.contracts.ports import (  # noqa: E402
    AttemptIdentity, CommandResult, Selection, TaskContext, ToolRequest, VerificationResult,
)
from app.db import Attempt, Database, Policy  # noqa: E402
from app.knowledge.graph import GraphService  # noqa: E402
from app.knowledge.graph_types import IndexGraphRequest  # noqa: E402
from app.projects.models import PlanDraft, ProjectRegistration, RunRequest, TaskDraft  # noqa: E402
from app.projects.service import ProjectService  # noqa: E402
from app.scheduler import Scheduler  # noqa: E402
from app.workspace.merge import MergeApproval, MergeQueue  # noqa: E402
from app.workspace.service import BranchAdoption, WorkspaceService  # noqa: E402

MODE = "offline_fixture"
INTEGRATION = "refs/heads/factory/integration/compare"
WORKER = "refs/heads/factory/compare/worker"
CHECK_TIMEOUT_SECONDS = 30
FIXTURE_PY = """VERSION = 'base'


def normalize(code: str) -> str:
    return ' '.join(code.strip().split())
"""
PATCHED_PY = """VERSION = 'base'


def normalize(code: str) -> str:
    return ' '.join(code.strip().split())


def sku_key(code: str) -> str:
    return normalize(code).lower().replace(' ', '-')
"""
TEST_PY = """import unittest

from catalog import normalize, sku_key


class SkuTest(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize('  AB  12 '), 'AB 12')

    def test_sku_key(self):
        self.assertEqual(sku_key('  AB  12 '), 'ab-12')
"""
TASK = {
    "id": "comparison-sku-key",
    "title": "Expose sku_key in catalog.py",
    "brief": "Add a deterministic sku_key helper that lowercases and hyphenates normalized codes.",
    "acceptance": [
        "python -B -m unittest discover -s tests -p test_sku.py passes",
        "git diff --check reports no whitespace errors",
    ],
    "limits": {
        "max_attempts": 1,
        "check_timeout_seconds": CHECK_TIMEOUT_SECONDS,
        "provider_requests": 0,
        "hosted_model": "none (offline fixture)",
    },
    "checks": (
        ("unittest", [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-p", "test_sku.py"]),
        ("git-diff-check", ["git", "diff", "--check"]),
    ),
}


def git_env() -> dict[str, str]:
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    return environment


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", "user.name=GraphSync Comparison", "-c", "user.email=compare@example.invalid",
         "-c", "core.autocrlf=false", "-C", str(cwd), *args],
        text=True, capture_output=True, env=git_env(), timeout=CHECK_TIMEOUT_SECONDS, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


@contextmanager
def timed(target: dict, name: str):
    started = time.perf_counter()
    try:
        yield
    finally:
        target[name] = round((time.perf_counter() - started) * 1000, 3)


class OfflineWorker:
    """Injectable stand-in for a coding worker; records fixture-only token bookkeeping."""

    def __init__(self) -> None:
        self.edits = 0
        self.fixture_input_tokens = 0
        self.fixture_output_tokens = 0

    def apply(self, root: Path) -> None:
        (root / "catalog.py").write_text(PATCHED_PY, encoding="utf-8", newline="\n")
        self.edits += 1
        # Bookkeeping for a synthetic prompt/response pair. These are assigned fixture
        # values, not provider metering, and must never be reported as measured usage.
        self.fixture_input_tokens += 128
        self.fixture_output_tokens += 32


def run_checks(root: Path, base: str | None, run: dict, worker: OfflineWorker) -> bool:
    """Execute the agreed checks and record real exit codes, stdout and timeouts."""
    passed = True
    for name, argv in TASK["checks"]:
        command = list(argv)
        if name == "git-diff-check" and base is not None:
            command.extend([base, "HEAD"])
        started = time.perf_counter()
        result = None
        try:
            result = subprocess.run(
                command, cwd=str(root), text=True, capture_output=True,
                timeout=CHECK_TIMEOUT_SECONDS, check=False,
            )
            exit_code = result.returncode
            stdout = result.stdout.strip()[-2000:]
            timed_out = False
        except subprocess.TimeoutExpired as error:
            exit_code = None
            stdout = str(error.stdout or "")[-2000:]
            timed_out = True
            run["timeouts"].append(f"{name} exceeded {CHECK_TIMEOUT_SECONDS}s")
        elapsed = round((time.perf_counter() - started) * 1000, 3)
        ok = exit_code == 0
        passed = passed and ok
        run["checks"].append({
            "name": name, "argv": command, "exit_code": exit_code, "passed": ok,
            "timed_out": timed_out, "stdout_tail": stdout, "elapsed_ms": elapsed,
        })
    run["local_processing_ms"]["checks"] = round(
        sum(check["elapsed_ms"] for check in run["checks"]), 3,
    )
    return passed


def diff(root: Path, base: str | None) -> str:
    if base is None:
        return git(root, "diff", "--no-ext-diff", "--unified=3", "--", "catalog.py")
    return git(root, "diff", "--no-ext-diff", "--unified=3", base, "HEAD", "--", "catalog.py")


def seed_origin(root: Path) -> tuple[Path, str]:
    origin = root / "origin"
    origin.mkdir()
    git(origin, "init", "--initial-branch=main")
    (origin / "catalog.py").write_text(FIXTURE_PY, encoding="utf-8", newline="\n")
    (origin / "tests").mkdir()
    (origin / "tests" / "test_sku.py").write_text(TEST_PY, encoding="utf-8", newline="\n")
    git(origin, "add", "--all")
    git(origin, "commit", "-m", "Fixture base")
    base = git(origin, "rev-parse", "HEAD")
    git(origin, "branch", INTEGRATION.removeprefix("refs/heads/"))
    git(origin, "branch", WORKER.removeprefix("refs/heads/"))
    return origin, base


def clone(root: Path, origin: Path, name: str, base: str) -> Path:
    target = root / name
    git(root, "clone", "--quiet", "--no-hardlinks", str(origin), str(target))
    git(target, "branch", INTEGRATION.removeprefix("refs/heads/"), base)
    git(target, "branch", WORKER.removeprefix("refs/heads/"), base)
    return target


def conventional_run(root: Path, origin: Path, base: str) -> dict:
    run = {
        "workflow": "conventional_direct_tools",
        "checks": [], "failures": [], "timeouts": [],
        "local_processing_ms": {}, "diff": "", "acceptance": {},
    }
    worker = OfflineWorker()
    checkout = clone(root, origin, "conventional", base)
    started = time.perf_counter()
    try:
        with timed(run["local_processing_ms"], "setup"):
            existing = (checkout / "catalog.py").read_text(encoding="utf-8")
            if "def sku_key" in existing:
                run["failures"].append("Fixture already contained sku_key")
        with timed(run["local_processing_ms"], "worker_edit"):
            worker.apply(checkout)
        passed = run_checks(checkout, None, run, worker)
        with timed(run["local_processing_ms"], "diff"):
            run["diff"] = diff(checkout, None)
        run["acceptance"] = {item: passed for item in TASK["acceptance"]}
    except Exception as error:  # record the observation instead of inventing a result
        run["failures"].append(f"{type(error).__name__}: {error}")
        run["acceptance"] = {item: False for item in TASK["acceptance"]}
    finally:
        run["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 3)
        run["provider"] = {
            "requests": 0,
            "reported_tokens": None,
            "fixture_estimates": {
                "input": worker.fixture_input_tokens, "output": worker.fixture_output_tokens,
            },
            "note": "Direct tooling makes no provider request; estimates are fixture bookkeeping only.",
        }
    return run


def graphsync_run(root: Path, origin: Path, base: str) -> dict:
    run = {
        "workflow": "graphsync_factory_flow",
        "checks": [], "failures": [], "timeouts": [],
        "local_processing_ms": {}, "diff": "", "acceptance": {}, "stages": {},
    }
    worker = OfflineWorker()
    checkout = clone(root, origin, "graphsync", base)
    database = Database(root / "comparison.sqlite3")
    database.migrate()
    started = time.perf_counter()
    try:
        with timed(run["local_processing_ms"], "setup"):
            projects = ProjectService(database)
            registration = projects.register(ProjectRegistration(
                repo_root=str(checkout), integration_ref=INTEGRATION,
                goal="Offline same-task comparison",
            ))
            project_id = registration.project.id
            draft = PlanDraft(requirements=TASK["brief"], max_attempts=1, tasks=(
                TaskDraft(id=uuid4(), title=TASK["title"], acceptance=tuple(TASK["acceptance"]),
                          target_ref=WORKER, planned_paths=("catalog.py",)),
            ))
            plan = projects.create_plan(project_id, draft)
            approved = projects.approve_plan(project_id, plan.id, plan.version)
            started_run, created = projects.start_run(
                project_id, RunRequest(plan_id=plan.id, expected_version=approved.version),
                "comparison-run",
            )
            if not created:
                run["failures"].append("Run was replayed instead of created")
            task = started_run.tasks[0]

        attempt_id = uuid4()
        with timed(run["local_processing_ms"], "dispatch"):
            workspace = WorkspaceService(database, project_id, root / "managed")
            provisioned = workspace.provision(
                run_id=started_run.run.id, task_id=task.id, attempt_id=attempt_id,
                base_sha=base, adoption=BranchAdoption(WORKER, base, uuid4()),
            )
            # WorkspaceService records the exact absolute worktree path.
            with database.read(project_id) as repos:
                worktree = Path(repos.workspaces.get(provisioned.worktree_id).path)
            with database.transaction(project_id) as repos:
                repos.attempts.add(Attempt(
                    id=attempt_id, project_id=project_id, task_id=task.id, run_id=started_run.run.id,
                    snapshot_id=provisioned.id, worktree_id=provisioned.worktree_id,
                    state=Execution.QUEUED, created_at=datetime.now(timezone.utc),
                ))
            scheduler = Scheduler(database)
            running = scheduler.record_attempt(
                project_id, task.id, attempt_id, Execution.RUNNING,
                expected_version=task.version, provider="local", session_id="offline-comparison",
            )
            run["stages"]["dispatch_attempt"] = str(attempt_id)

        with timed(run["local_processing_ms"], "capability_grant"):
            policy = Policy(
                project_id=project_id, version=2, created_at=datetime.now(timezone.utc), approval_id=uuid4(),
                rules=({
                    "effect": "allow", "capability_id": "read-source", "roles": ["frontend"],
                    "providers": ["local"], "refs": [WORKER], "tasks": [str(task.id)], "paths": ["catalog.py"],
                },),
            )
            with database.transaction(project_id) as repos:
                repos.policies.add(policy)
                repos.projects.activate_policy(2, expected_version=1)
            gateway = CapabilityGateway(database)
            identity = AttemptIdentity(project_id=project_id, task_id=task.id, attempt_id=attempt_id,
                                       snapshot_id=provisioned.id)
            grant = gateway.issue(
                Selection(capability_ids=("read-source",), reason_code="offline-fixture"),
                TaskContext(identity=identity, role="frontend", summary="Untrusted task text",
                            allowed_paths=("catalog.py",)),
            )
            invocation = gateway.invoke(project_id, grant.credential.get_secret_value(), ToolRequest(
                request_id=uuid4(), grant_id=grant.grant.id, capability_id="read-source",
                arguments={"path": "catalog.py"},
            ))
            run["stages"]["capability_allowed"] = invocation.authorization.allowed

        with timed(run["local_processing_ms"], "worker_edit"):
            worker.apply(worktree)
            git(worktree, "add", "catalog.py")
            git(worktree, "commit", "-m", "Add sku_key")
            head = git(worktree, "rev-parse", "HEAD")
            committed = workspace.refresh(provisioned.worktree_id)

        with timed(run["local_processing_ms"], "verification"):
            completed = scheduler.record_attempt(
                project_id, task.id, attempt_id, Execution.COMPLETED, expected_version=running.version,
            )
            unit_ok = run_checks(worktree, base, run, worker)
            diff_result = subprocess.run(
                ["git", "-C", str(checkout), "diff", "--check", base, head],
                text=True, capture_output=True, timeout=CHECK_TIMEOUT_SECONDS, check=False,
            )
            if diff_result.returncode != 0:
                run["failures"].append(f"git diff --check candidate failed: {diff_result.stderr.strip()}")
            report = VerificationResult(
                snapshot_id=committed.id,
                checks=tuple(CommandResult(state="exited", exit_code=check["exit_code"])
                             for check in run["checks"]),
            )
            verified = scheduler.record_verification(
                project_id, task.id, report, expected_version=completed.version,
            )
            run["stages"]["verification_stage"] = verified.stage.value

        with timed(run["local_processing_ms"], "graph_index"):
            graph_snapshot = Snapshot(
                id=uuid5(project_id, f"{WORKER}\0{head}"), project_id=project_id,
                ref=WORKER, commit_sha=head, state="ready",
            )
            with database.transaction(project_id) as repos:
                if repos.snapshots.get(graph_snapshot.id) is None:
                    repos.snapshots.add(graph_snapshot)
            graph = GraphService(database, projects)
            view = graph.index(project_id, IndexGraphRequest(
                snapshot_id=graph_snapshot.id, ref=WORKER, commit_sha=head,
            ))
            run["stages"]["graph_nodes"] = len(view.nodes)
            run["stages"]["graph_edges"] = len(view.edges)

        with timed(run["local_processing_ms"], "merge_gate"):
            queue = MergeQueue(database, project_id, root / "managed",
                               owned_integration_ref=INTEGRATION)
            candidate = queue.prepare(committed.id, base)
            checked = queue.record_checks(candidate.id, candidate.version, VerificationResult(
                snapshot_id=candidate.candidate_snapshot_id,
                checks=(CommandResult(state="exited", exit_code=0),),
            ))
            approval = MergeApproval(
                id=uuid4(), candidate_id=candidate.id, source_sha=head,
                expected_target_sha=base, candidate_sha=candidate.candidate_sha,
            )
            approved_candidate = queue.approve(approval, checked.version)
            published = queue.publish(approved_candidate.id, approved_candidate.version)
            run["stages"]["candidate_state"] = published.state
            for state in (Integration.PROPOSED, Integration.CHECKING, Integration.VERIFIED, Integration.MERGED):
                verified = scheduler.record_integration(
                    project_id, task.id, state, candidate.id, expected_version=verified.version,
                )
            run["stages"]["integration_state"] = verified.integration_state.value

        with timed(run["local_processing_ms"], "diff"):
            run["diff"] = diff(worktree, base)
        passed = unit_ok and diff_result.returncode == 0 and bool(run["diff"])
        run["acceptance"] = {item: passed for item in TASK["acceptance"]}
    except Exception as error:
        run["failures"].append(f"{type(error).__name__}: {error}")
        for item in TASK["acceptance"]:
            run["acceptance"].setdefault(item, False)
    finally:
        run["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 3)
        run["provider"] = {
            "requests": 0,
            "reported_tokens": None,
            "fixture_estimates": {
                "input": worker.fixture_input_tokens, "output": worker.fixture_output_tokens,
            },
            "note": "Offline adapters only; estimates are assigned fixture bookkeeping, not provider usage.",
        }
    return run


def markdown(report: dict) -> str:
    def row(label, first, second):
        return f"| {label} | {first} | {second} |"

    conventional, graphsync = report["runs"]
    lines = [
        "# Offline same-task comparison",
        "",
        "MODE: **OFFLINE FIXTURE**. No hosted model, Gemini request or real Codex process was called.",
        "All token values below are assigned fixture bookkeeping, not provider-reported usage.",
        "",
        f"Task: {TASK['title']} (`{TASK['id']}`)",
        "",
        "| Measure | Conventional direct tools | GraphSync factory flow |",
        "|---|---|---|",
        row("elapsed_ms (measured)", conventional["elapsed_ms"], graphsync["elapsed_ms"]),
        row("provider requests", conventional["provider"]["requests"], graphsync["provider"]["requests"]),
        row("provider reported tokens", "unreported (no call)", "unreported (no call)"),
        row("fixture input tokens (assigned)", conventional["provider"]["fixture_estimates"]["input"],
            graphsync["provider"]["fixture_estimates"]["input"]),
        row("fixture output tokens (assigned)", conventional["provider"]["fixture_estimates"]["output"],
            graphsync["provider"]["fixture_estimates"]["output"]),
        row("diffs identical", report["comparison"]["diffs_identical"], ""),
        row("acceptance identical", report["comparison"]["acceptance_identical"], ""),
        row("failures", conventional["failures"] or "none", graphsync["failures"] or "none"),
        row("timeouts", conventional["timeouts"] or "none", graphsync["timeouts"] or "none"),
        "",
        "## Local processing stages (measured, ms)",
        "",
        "| Stage | Conventional | GraphSync |",
        "|---|---:|---:|",
    ]
    for stage in sorted(set(conventional["local_processing_ms"]) | set(graphsync["local_processing_ms"])):
        lines.append(row(stage, conventional["local_processing_ms"].get(stage, "n/a"),
                         graphsync["local_processing_ms"].get(stage, "n/a")))
    lines += ["", "## Checks", ""]
    for run in report["runs"]:
        lines.append(f"### {run['workflow']}")
        for check in run["checks"]:
            lines.append(f"- {check['name']}: exit={check['exit_code']} passed={check['passed']} "
                         f"timed_out={check['timed_out']} elapsed_ms={check['elapsed_ms']}")
        lines.append("")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(ROOT / ".graphsync" / "evidence" / "comparison"),
                        help="Directory for report.json and report.md")
    args = parser.parse_args()
    output = Path(args.out).resolve()
    output.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="graphsync-comparison-"))
    try:
        origin, base = seed_origin(root)
        conventional = conventional_run(root, origin, base)
        graphsync = graphsync_run(root, origin, base)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    report = {
        "schema_version": 1,
        "measurement_mode": MODE,
        "live_model_called": False,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "base_commit": base,
        "task": TASK,
        "runs": [conventional, graphsync],
        "comparison": {
            "diffs_identical": conventional["diff"] == graphsync["diff"],
            "acceptance_identical": conventional["acceptance"] == graphsync["acceptance"],
            "elapsed_delta_ms": round(graphsync["elapsed_ms"] - conventional["elapsed_ms"], 3),
            "statement": "One local fixture case only; not a benchmark or a claim of model performance.",
        },
    }
    (output / "report.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    (output / "report.md").write_text(markdown(report), encoding="utf-8")
    print(f"Wrote {output / 'report.json'} and {output / 'report.md'}")
    print(f"mode={MODE} diffs_identical={report['comparison']['diffs_identical']} "
          f"acceptance_identical={report['comparison']['acceptance_identical']}")
    return 0 if not any(run["failures"] or run["timeouts"] for run in report["runs"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
