"""Bounded process transport.

No shell string is ever built: every command is an argv tuple, every executable must
appear in a static allowlist, and the environment is rebuilt from an allowlist before
a process is started. The provider transport is injectable, so normal tests never
launch a real agent.
"""

from collections.abc import Mapping
from dataclasses import dataclass
import os
from pathlib import Path
from subprocess import DEVNULL, PIPE, Popen, TimeoutExpired
from threading import Event
import time
from typing import Literal, Protocol
from uuid import UUID

from app.db import Database
from app.scheduler import SchedulerError

TransportState = Literal["exited", "timed_out", "canceled", "denied", "unavailable"]

# Deliberately small: inherited credentials, tokens and provider secrets are dropped.
ALLOWED_ENV_NAMES = frozenset({
    "PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE",
    "COMSPEC", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "LANG", "LC_ALL",
    "PYTHONIOENCODING", "PYTHONPATH",
})
SECRET_MARKERS = ("TOKEN", "KEY", "SECRET", "CREDENTIAL", "PASSWORD", "PASSWD", "AUTH", "COOKIE")
FIXED_ENV = {
    "GIT_TERMINAL_PROMPT": "0",
    "NO_COLOR": "1",
    "CI": "1",
    "PYTHONUNBUFFERED": "1",
}
SHELL_MARKERS = ("\x00", "`", "$(", "&&", "||", ";")


class ExecutionDenied(SchedulerError):
    """A policy denial mapped by the existing scheduler error handler."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(code, message)


def safe_environment(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """Copy only allowlisted, bounded variables and overwrite fixed safe values."""
    environment: dict[str, str] = {}
    for name in ALLOWED_ENV_NAMES:
        value = os.environ.get(name)
        if value is not None and len(value) <= 4096 and not _looks_secret(name):
            environment[name] = value
    environment.update(FIXED_ENV)
    for name, value in (extra or {}).items():
        if name not in ALLOWED_ENV_NAMES or name in FIXED_ENV or _looks_secret(name):
            continue
        if isinstance(value, str) and len(value) <= 4096:
            environment[name] = value
    return environment


def _looks_secret(name: str) -> bool:
    upper = name.upper()
    return any(marker in upper for marker in SECRET_MARKERS)


def validate_argv(argv: tuple[str, ...], allowed_executables: frozenset[str]) -> None:
    """Reject any command shape outside the static allowlist."""
    if not argv or not isinstance(argv, tuple) or any(not isinstance(item, str) for item in argv):
        raise ExecutionDenied("argv_denied", "Command must be a non-empty argv tuple")
    executable = Path(argv[0]).name.casefold()
    if executable not in {item.casefold() for item in allowed_executables}:
        raise ExecutionDenied("argv_denied", "Executable is not allowlisted")
    if sum(len(item) for item in argv) > 20_000 or any(len(item) > 4_096 for item in argv):
        raise ExecutionDenied("argv_limit_exceeded", "Command arguments exceed their bound")
    for item in argv[1:]:
        if any(marker in item for marker in SHELL_MARKERS):
            raise ExecutionDenied("argv_denied", "Shell control characters are not allowed in argv")


class Cancellation(Protocol):
    def cancelled(self) -> bool: ...


class CancellationToken:
    """Explicit, thread-safe cancellation handle handed to the transport."""

    def __init__(self) -> None:
        self._event = Event()

    def cancel(self) -> None:
        self._event.set()

    def cancelled(self) -> bool:
        return self._event.is_set()


@dataclass(frozen=True)
class TransportResult:
    state: TransportState
    exit_code: int | None
    stdout: bytes
    stderr: bytes
    duration_ms: int
    error: str | None = None

    @property
    def output(self) -> bytes:
        return self.stdout + self.stderr


@dataclass(frozen=True)
class ProbeResult:
    exit_code: int | None
    output: bytes
    duration_ms: int
    error: str | None = None


class WorkerTransport(Protocol):
    def run(
        self, *, argv: tuple[str, ...], cwd: Path, environment: Mapping[str, str],
        timeout_seconds: int, input_data: bytes | None, cancellation: Cancellation,
    ) -> TransportResult: ...

    def probe(
        self, *, argv: tuple[str, ...], cwd: Path, environment: Mapping[str, str],
        timeout_seconds: int,
    ) -> ProbeResult: ...


def run_bounded(
    argv: tuple[str, ...], *, cwd: Path, environment: Mapping[str, str], timeout_seconds: int,
    input_data: bytes | None, cancellation: Cancellation | None,
    allowed_executables: frozenset[str], poll_seconds: float = 0.05,
    termination_grace: float = 1.0,
) -> TransportResult:
    """Run an allowlisted argv tuple with a hard deadline and explicit cancellation."""
    validate_argv(argv, allowed_executables)
    if timeout_seconds < 1 or timeout_seconds > 900:
        raise ExecutionDenied("timeout_invalid", "Timeout must be between 1 and 900 seconds")
    started = time.monotonic()
    if cancellation is not None and cancellation.cancelled():
        return TransportResult("canceled", None, b"", b"", 0, "canceled_before_start")
    try:
        process = Popen(
            list(argv), cwd=str(cwd), env=dict(environment), shell=False,
            stdin=PIPE if input_data is not None else DEVNULL,
            stdout=PIPE, stderr=PIPE, start_new_session=True,
        )
    except OSError as error:
        return TransportResult("unavailable", None, b"", b"", _elapsed_ms(started), str(error.__class__.__name__))

    deadline = started + timeout_seconds
    output, errors = b"", b""
    while True:
        remaining = deadline - time.monotonic()
        if cancellation is not None and cancellation.cancelled():
            _stop(process, termination_grace)
            output, errors = _drain(process, output, errors)
            return TransportResult("canceled", process.returncode, output, errors, _elapsed_ms(started), "canceled")
        if remaining <= 0:
            _stop(process, termination_grace)
            output, errors = _drain(process, output, errors)
            return TransportResult("timed_out", None, output, errors, _elapsed_ms(started), "deadline_exceeded")
        try:
            stdout, stderr = process.communicate(input=input_data, timeout=min(remaining, poll_seconds))
            output, errors = output + (stdout or b""), errors + (stderr or b"")
            input_data = None
            return TransportResult("exited", process.returncode, output, errors, _elapsed_ms(started))
        except TimeoutExpired as expired:
            output += expired.stdout or b""
            errors += expired.stderr or b""


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.monotonic() - started) * 1_000))


def _stop(process: Popen, grace: float) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=grace)
    except TimeoutExpired:
        process.kill()
        process.wait(timeout=grace)


def _drain(process: Popen, output: bytes, errors: bytes) -> tuple[bytes, bytes]:
    try:
        stdout, stderr = process.communicate(timeout=1)
        return output + (stdout or b""), errors + (stderr or b"")
    except (TimeoutExpired, OSError):
        return output, errors


class LocalWorkerTransport:
    """Real Codex-like CLI transport. Constructed only by explicit wiring."""

    ALLOWED = frozenset({"codex", "codex.exe", "codex.cmd"})

    def run(
        self, *, argv: tuple[str, ...], cwd: Path, environment: Mapping[str, str],
        timeout_seconds: int, input_data: bytes | None, cancellation: Cancellation,
    ) -> TransportResult:
        return run_bounded(
            argv, cwd=cwd, environment=environment, timeout_seconds=timeout_seconds,
            input_data=input_data, cancellation=cancellation, allowed_executables=self.ALLOWED,
        )

    def probe(
        self, *, argv: tuple[str, ...], cwd: Path, environment: Mapping[str, str],
        timeout_seconds: int,
    ) -> ProbeResult:
        if timeout_seconds < 1 or timeout_seconds > 30:
            raise ExecutionDenied("timeout_invalid", "Probe timeout must be between 1 and 30 seconds")
        result = run_bounded(
            argv, cwd=cwd, environment=environment, timeout_seconds=timeout_seconds,
            input_data=None, cancellation=None, allowed_executables=self.ALLOWED,
        )
        return ProbeResult(result.exit_code, result.output, result.duration_ms, result.error)


class WorktreeResolver(Protocol):
    def path(self, worktree_id: UUID) -> Path: ...


class DatabaseWorktreeResolver:
    """Resolve only worktrees persisted by the trusted workspace service."""

    def __init__(self, database: Database, project_id: UUID, *, managed_root: Path | None = None) -> None:
        self._database = database
        self._project_id = project_id
        self._root = (managed_root or database.path.parent / "workspaces").resolve()

    def path(self, worktree_id: UUID) -> Path:
        with self._database.read(self._project_id) as repos:
            worktree = repos.workspaces.get(worktree_id)
        if worktree is None or worktree.state == "unavailable":
            raise ExecutionDenied("worktree_unavailable", "Worktree is not active in this project")
        path = Path(worktree.path)
        if path != self._root / str(worktree.id) or path.resolve() != path or (
            not path.is_relative_to(self._root)
        ):
            raise ExecutionDenied("worktree_outside_scope", "Worktree path is outside the managed root")
        return path

