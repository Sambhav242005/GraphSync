"""Isolated, bounded check runner with revision-tied raw evidence.

Only pre-registered argv templates can run. Raw stdout/stderr bytes are hashed,
retained in the outbox event and referenced by an immutable artifact evidence row;
a failing check never deletes its evidence.
"""

from base64 import b64encode
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from subprocess import DEVNULL, PIPE, Popen, TimeoutExpired
import time
from typing import Literal, Protocol
from uuid import UUID, uuid4

from app.contracts.domain import Evidence
from app.contracts.ports import CommandResult
from app.db import Database

from .transport import Cancellation, CancellationToken, ExecutionDenied, safe_environment, validate_argv
from .types import CheckExecution, CheckRequest

# Host shell is never used; each entry is a fixed argv template.
CHECK_REGISTRY: dict[str, tuple[str, ...]] = {
    "python-unittest": ("python", "-B", "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"),
    "python-compile": ("python", "-B", "-m", "compileall", "-q", "app"),
    "node-typecheck": ("npx", "tsc", "--noEmit"),
}
COMMAND_EXECUTABLES = frozenset({"python", "python.exe", "npx", "node"})


def _now() -> datetime:
    return datetime.now(timezone.utc)


class CommandTransport(Protocol):
    def run(
        self, *, argv: tuple[str, ...], cwd: Path, environment: dict[str, str],
        timeout_seconds: int, input_data: bytes | None, cancellation: Cancellation,
    ): ...


@dataclass(frozen=True)
class CommandOutcome:
    state: Literal["exited", "timed_out", "canceled", "denied", "unavailable"]
    exit_code: int | None
    output: bytes
    duration_ms: int
    error: str | None = None


class LocalCommandTransport:
    def run(
        self, *, argv: tuple[str, ...], cwd: Path, environment: dict[str, str],
        timeout_seconds: int, input_data: bytes | None, cancellation: Cancellation,
    ) -> CommandOutcome:
        validate_argv(argv, COMMAND_EXECUTABLES)
        if not 1 <= timeout_seconds <= 900:
            raise ExecutionDenied("timeout_invalid", "Check timeout must be between 1 and 900 seconds")
        started = time.monotonic()
        if cancellation.cancelled():
            return CommandOutcome("canceled", None, b"", 0, "canceled_before_start")
        try:
            process = Popen(
                list(argv), cwd=str(cwd), env=environment, shell=False,
                stdin=DEVNULL, stdout=PIPE, stderr=PIPE, start_new_session=True,
            )
        except OSError as error:
            return CommandOutcome("unavailable", None, b"", 0, error.__class__.__name__)
        try:
            stdout, stderr = process.communicate(timeout=timeout_seconds)
            return CommandOutcome("exited", process.returncode, stdout + stderr, _elapsed(started))
        except TimeoutExpired as expired:
            process.kill()
            stdout, stderr = process.communicate()
            output = (expired.stdout or b"") + (expired.stderr or b"") + (stdout or b"") + (stderr or b"")
            return CommandOutcome("timed_out", None, output, _elapsed(started), "deadline_exceeded")


def _elapsed(started: float) -> int:
    return max(0, int((time.monotonic() - started) * 1_000))


class IsolatedTestRunner:
    """Run a registered check in an attempt-owned worktree and keep its evidence."""

    def __init__(
        self, database: Database, transport: CommandTransport, worktree_path, *,
        max_output_bytes: int = 65_536, clock=_now,
    ) -> None:
        if not 1_024 <= max_output_bytes <= 1_048_576:
            raise ValueError("Evidence output cap must be between 1 KiB and 1 MiB")
        self._database = database
        self._transport = transport
        self._worktree_path = worktree_path
        self._max_output = max_output_bytes
        self._clock = clock

    @property
    def checks(self) -> tuple[str, ...]:
        return tuple(sorted(CHECK_REGISTRY))

    def run(self, project_id: UUID, request: CheckRequest) -> CheckExecution:
        template = CHECK_REGISTRY.get(request.check_id)
        if template is None:
            raise ExecutionDenied("check_not_allowed", "Check id is not in the static allowlist")
        with self._database.read(project_id) as repos:
            task = repos.tasks.get(request.task_id)
            snapshot = repos.snapshots.get(request.expected_snapshot_id)
            if task is None:
                raise ExecutionDenied("task_not_found", "Task is outside this project")
            if snapshot is None or snapshot.commit_sha != request.expected_commit_sha or snapshot.state == "unavailable":
                raise ExecutionDenied("snapshot_changed", "Check snapshot does not match the exact revision")
            if snapshot.overlay_hash is not None:
                raise ExecutionDenied("committed_snapshot_required", "Checks need a committed revision")
            attempt = next(
                (item for item in repos.attempts.for_task(task.id)
                 if item.snapshot_id == snapshot.id and item.worktree_id == snapshot.worktree_id),
                None,
            )
            if attempt is None or snapshot.worktree_id is None:
                raise ExecutionDenied("attempt_scope_unavailable", "No attempt owns this exact worktree snapshot")
            run_id = task.run_id
        cwd = self._worktree_path.path(snapshot.worktree_id)
        environment = safe_environment({"PYTHONPATH": str(cwd)})
        outcome: CommandOutcome = self._transport.run(
            argv=template, cwd=cwd, environment=environment,
            timeout_seconds=request.timeout_seconds, input_data=None, cancellation=CancellationToken(),
        )
        raw = outcome.output
        digest = sha256(raw).hexdigest()
        total = len(raw)
        truncated = total > self._max_output
        retained = raw[: self._max_output]
        state = {
            "exited": "exited", "timed_out": "timed_out", "denied": "denied",
        }.get(outcome.state, "unavailable")
        artifact_id = uuid4()
        with self._database.transaction(project_id) as repos:
            repos.evidence.add(Evidence(
                id=artifact_id, project_id=project_id, snapshot_id=snapshot.id,
                kind="artifact", content_hash=digest, source_id=attempt.id,
            ))
            repos.events.append(
                "verification.completed",
                {
                    "task_id": str(task.id), "attempt_id": str(attempt.id), "check_id": request.check_id,
                    "state": state, "exit_code": outcome.exit_code if state == "exited" else None,
                    "artifact_id": str(artifact_id), "output_sha256": digest, "output_bytes": total,
                    "truncated": truncated, "raw_b64": b64encode(retained).decode("ascii"),
                    "output_preview": raw[:4_096].decode("utf-8", "replace"),
                    "worktree_id": str(snapshot.worktree_id), "ref": snapshot.ref,
                    "commit_sha": snapshot.commit_sha, "graph_revision": snapshot.graph_revision,
                },
                run_id=run_id, ref=snapshot.ref, snapshot_id=snapshot.id,
                graph_revision=snapshot.graph_revision,
            )
        result = CommandResult(
            state=state, exit_code=outcome.exit_code if state == "exited" else None,
            artifact_ids=(artifact_id,),
        )
        return CheckExecution(
            task_id=task.id, check_id=request.check_id, result=result, snapshot_id=snapshot.id,
            ref=snapshot.ref, commit_sha=snapshot.commit_sha, worktree_id=snapshot.worktree_id,
            output_sha256=digest, output_bytes=total, truncated=truncated,
            output_preview=raw[:4_096].decode("utf-8", "replace"),
        )
