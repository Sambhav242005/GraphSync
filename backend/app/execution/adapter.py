"""Typed, injectable Codex-like worker adapter.

The adapter never accepts a shell string or a caller-supplied argv. It builds one fixed
argv shape from typed inputs, runs it through the injected transport with a bounded
environment, and reports usage as ``unknown`` unless the provider actually supplied
numeric counts.
"""

from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Protocol
from uuid import UUID, uuid4

from app.contracts.ports import (
    Assignment,
    CapabilityManifest,
    ContextManifest,
    DeliveryReceipt,
    SessionEvent,
    SessionRef,
    Usage,
)

from .transport import (
    CancellationToken,
    ExecutionDenied,
    ProbeResult,
    TransportResult,
    WorkerTransport,
    safe_environment,
    validate_argv,
)
from .types import ProviderCapabilities, WorkerInvocation

EXECUTABLES = frozenset({"codex", "codex.exe", "codex.cmd"})
_VERSION = re.compile(r"^codex\s+([0-9][^\s]*)", re.IGNORECASE)
MAX_PROMPT_BYTES = 8_000


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _unknown_capabilities(provider: str, timestamp: datetime, reason: str | None = None) -> ProviderCapabilities:
    return ProviderCapabilities(provider=provider, probed_at=timestamp, reason=reason)


@dataclass
class _Session:
    ref: SessionRef
    invocation: WorkerInvocation
    cancellation: CancellationToken
    result: TransportResult | None = None
    events: tuple[SessionEvent, ...] = ()
    usage: Usage | None = None
    canceled: bool = False


class WorkerAdapter(Protocol):
    def start(self, assignment: Assignment, context: ContextManifest, grant: CapabilityManifest) -> SessionRef: ...

    def events(self, session: SessionRef) -> Iterator[SessionEvent]: ...

    def cancel(self, session: SessionRef) -> None: ...

    def probe(self) -> ProviderCapabilities: ...

    def deliver_context(self, session: SessionRef, context: ContextManifest) -> DeliveryReceipt: ...

    def refresh_capabilities(self, session: SessionRef, grant: CapabilityManifest) -> DeliveryReceipt: ...


class CodexAdapter:
    """A bounded, deterministic worker adapter; provider calls go through ``transport``."""

    def __init__(
        self, transport: WorkerTransport, *, worktree_path, executable: str = "codex", model: str = "unknown",
        declared: ProviderCapabilities | None = None, timeout_seconds: int = 900,
        clock=_now, probe_cwd=None,
    ) -> None:
        if Path(executable).name.casefold() not in {item.casefold() for item in EXECUTABLES}:
            raise ExecutionDenied("argv_denied", "Worker executable is not allowlisted")
        if not 1 <= timeout_seconds <= 900:
            raise ExecutionDenied("timeout_invalid", "Worker timeout must be between 1 and 900 seconds")
        self._transport = transport
        self._worktree_path = worktree_path
        self._executable = executable
        self._model = model
        self._declared = declared
        self._timeout = timeout_seconds
        self._clock = clock
        self._probe_cwd = Path(probe_cwd) if probe_cwd is not None else Path.cwd()
        self._sessions: dict[str, _Session] = {}
        self._capabilities = _unknown_capabilities("codex", clock(), "not_probed")

    def build_argv(self, invocation: WorkerInvocation, cwd) -> tuple[str, ...]:
        """The only argv shape this adapter can produce."""
        argv = (
            self._executable, "exec", "--skip-git-repo-check", "--cd", str(cwd),
            "--output-format", "json", "--max-output-tokens", str(invocation.max_output_tokens), "-",
        )
        validate_argv(argv, EXECUTABLES)
        return argv

    def probe(self) -> ProviderCapabilities:
        """Probe the CLI version; never infer support that was not declared."""
        argv = (self._executable, "--version")
        validate_argv(argv, EXECUTABLES)
        try:
            result: ProbeResult = self._transport.probe(
                argv=argv, cwd=self._probe_cwd, environment=self._environment(), timeout_seconds=10,
            )
        except ExecutionDenied as error:
            return self._merge_probe(None, None, error.code)
        version = None
        if result.exit_code == 0:
            match = _VERSION.match(result.output.decode("utf-8", "replace").strip())
            version = match.group(1) if match else None
        return self._merge_probe(result, version, None)

    def _merge_probe(
        self, result: ProbeResult | None, version: str | None, reason: str | None,
    ) -> ProviderCapabilities:
        declared = self._declared
        supported = result is not None and result.exit_code == 0
        if declared is not None:
            capabilities = ProviderCapabilities(
                provider="codex",
                version=version or declared.version,
                supported=supported,
                supports_session_resume=declared.supports_session_resume,
                supports_cancel=declared.supports_cancel,
                supports_context_delivery=declared.supports_context_delivery,
                supports_capability_refresh=declared.supports_capability_refresh,
                usage_count_source=declared.usage_count_source,
                probed_at=self._clock(),
                reason=reason or ("probe_ok" if supported else "probe_unavailable"),
            )
        else:
            capabilities = _unknown_capabilities(
                "codex", self._clock(), reason or ("probe_ok" if supported else "probe_unavailable"),
            )
            capabilities = capabilities.model_copy(update={
                "supported": supported,
                "version": version if supported else None,
            })
        self._capabilities = capabilities
        return capabilities

    def start(self, assignment: Assignment, context: ContextManifest, grant: CapabilityManifest) -> SessionRef:
        identity = context.identity
        session_id = f"codex-{identity.attempt_id}"
        prompt = self._prompt(assignment, grant)
        invocation = WorkerInvocation(
            task_id=identity.task_id, attempt_id=identity.attempt_id, worktree_id=assignment.worktree_id,
            prompt=prompt, timeout_seconds=self._timeout,
        )
        cwd = self._worktree_path.path(assignment.worktree_id)
        argv = self.build_argv(invocation, cwd)
        cancellation = CancellationToken()
        session = _Session(
            ref=SessionRef(provider="codex", session_id=session_id, attempt_id=identity.attempt_id),
            invocation=invocation, cancellation=cancellation,
        )
        self._sessions[session_id] = session
        timestamp = self._clock()
        try:
            result = self._transport.run(
                argv=argv, cwd=cwd, environment=self._environment(),
                timeout_seconds=invocation.timeout_seconds,
                input_data=prompt.encode("utf-8"), cancellation=cancellation,
            )
        except ExecutionDenied as error:
            session.result = TransportResult("denied", None, b"", b"", 0, error.code)
            session.events = (SessionEvent(kind="failed", timestamp=timestamp, message=error.code),)
            raise
        session.result = result
        session.canceled = result.state == "canceled"
        usage = self._usage(result)
        session.usage = usage
        events = [SessionEvent(kind="started", timestamp=timestamp)]
        if usage is not None:
            events.append(SessionEvent(kind="usage", timestamp=timestamp, usage=usage))
        kind = {
            "exited": "completed" if result.exit_code == 0 else "failed",
            "timed_out": "failed",
            "canceled": "canceled",
            "denied": "failed",
            "unavailable": "unknown",
        }[result.state]
        events.append(SessionEvent(
            kind=kind, timestamp=timestamp,
            message=result.error or (f"exit_code={result.exit_code}" if result.state == "exited" else result.state),
        ))
        session.events = tuple(events)
        return session.ref

    def events(self, session: SessionRef) -> Iterator[SessionEvent]:
        stored = self._sessions.get(session.session_id)
        if stored is None or stored.ref != session:
            raise ExecutionDenied("session_unknown", "Session is not managed by this adapter")
        return iter(stored.events)

    def cancel(self, session: SessionRef) -> None:
        stored = self._sessions.get(session.session_id)
        if stored is None or stored.ref != session:
            raise ExecutionDenied("session_unknown", "Session is not managed by this adapter")
        stored.cancellation.cancel()
        stored.canceled = True
        if not any(event.kind == "canceled" for event in stored.events):
            stored.events = (*stored.events, SessionEvent(kind="canceled", timestamp=self._clock()))

    def deliver_context(self, session: SessionRef, context: ContextManifest) -> DeliveryReceipt:
        self._require(session)
        return DeliveryReceipt(state="unsupported", reason="context_delivery_unverified")

    def refresh_capabilities(self, session: SessionRef, grant: CapabilityManifest) -> DeliveryReceipt:
        self._require(session)
        return DeliveryReceipt(state="unsupported", reason="capability_refresh_unverified")

    def _require(self, session: SessionRef) -> _Session:
        stored = self._sessions.get(session.session_id)
        if stored is None or stored.ref != session:
            raise ExecutionDenied("session_unknown", "Session is not managed by this adapter")
        return stored

    def _environment(self) -> dict[str, str]:
        # The worker never inherits a host PYTHONPATH that could inject modules.
        return safe_environment({"PYTHONPATH": ""})

    def _prompt(self, assignment: Assignment, grant: CapabilityManifest) -> str:
        paths = ", ".join(grant.grant.allowed_paths)
        capabilities = ", ".join(grant.grant.capability_ids)
        text = f"Task: {assignment.task.summary}\nGranted paths: {paths}\nCapabilities: {capabilities}"
        return text[:MAX_PROMPT_BYTES]

    def _usage(self, result: TransportResult) -> Usage:
        counts = self._parse_counts(result.output)
        model = self._model
        if counts is not None and "model" in counts and isinstance(counts["model"], str) and counts["model"]:
            model = counts["model"][:128]
        return Usage(
            call_id=uuid4(), provider="codex", model=model, category="worker",
            count_source="provider" if counts is not None else "unknown",
            input_tokens=counts.get("input_tokens") if counts else None,
            output_tokens=counts.get("output_tokens") if counts else None,
            cached_input_tokens=counts.get("cached_input_tokens") if counts else None,
            duration_ms=result.duration_ms,
        )

    @staticmethod
    def _parse_counts(output: bytes) -> dict | None:
        """Read provider counts only when they are explicitly numeric; never estimate."""
        for line in reversed(output.decode("utf-8", "replace").splitlines()[-8:]):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                payload = json.loads(line)
            except ValueError:
                continue
            if not isinstance(payload, dict):
                continue
            usage = payload.get("usage", payload)
            if not isinstance(usage, dict):
                continue
            counts: dict[str, int | str] = {}
            for key in ("input_tokens", "output_tokens", "cached_input_tokens"):
                value = usage.get(key)
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    counts[key] = value
            if "input_tokens" in counts and "output_tokens" in counts:
                if "cached_input_tokens" in counts and counts["cached_input_tokens"] > counts["input_tokens"]:
                    counts.pop("cached_input_tokens")
                model = payload.get("model")
                if isinstance(model, str):
                    counts["model"] = model
                return counts
        return None


class AsyncAgentAdapter:
    """Adapter facade matching the ``AgentAdapter`` port without blocking the event loop."""

    def __init__(self, adapter: CodexAdapter) -> None:
        self._adapter = adapter

    async def start(self, assignment: Assignment, context: ContextManifest, grant: CapabilityManifest) -> SessionRef:
        return self._adapter.start(assignment, context, grant)

    async def events(self, session: SessionRef) -> AsyncIterator[SessionEvent]:
        for event in self._adapter.events(session):
            yield event

    async def cancel(self, session: SessionRef) -> None:
        self._adapter.cancel(session)

    async def deliver_context(self, session: SessionRef, context: ContextManifest) -> DeliveryReceipt:
        return self._adapter.deliver_context(session, context)

    async def refresh_capabilities(self, session: SessionRef, grant: CapabilityManifest) -> DeliveryReceipt:
        return self._adapter.refresh_capabilities(session, grant)
