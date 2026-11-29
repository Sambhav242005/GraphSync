"""Issue and enforce read-only, attempt-bound capability grants."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from hmac import compare_digest
import logging
from secrets import token_urlsafe
from typing import Literal
from uuid import UUID, uuid4

from pydantic import SecretStr, TypeAdapter, ValidationError

from app.contracts.domain import Contract, ExecutionState, Project, Snapshot, Task
from app.contracts.ports import AttemptIdentity, Authorization, CapabilityMeta, Grant, Selection, TaskContext, ToolRequest
from app.db import Database, UnitOfWork
from app.db.capability_audit import TokenBinding, ToolAudit
from app.ingestion.git_source import GitSourceError

from .policy import CompiledPolicy, Limits, PathScope, ScopedPath, Selector, compile_policy, intersect
from .read_source import READ_SOURCE, ReadSourceArgs, SourceError, SourceResult, read_source

_LOG = logging.getLogger(__name__)
_PATHS = TypeAdapter(tuple[ScopedPath, ...])
_SELECTOR = TypeAdapter(Selector)
_ISSUABLE_STATES = {ExecutionState.QUEUED, ExecutionState.READY, ExecutionState.RUNNING}


class GatewayDenied(ValueError):
    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


@dataclass(frozen=True)
class IssuedCapability:
    grant: Grant
    credential: SecretStr


class Invocation(Contract):
    authorization: Authorization
    outcome: Literal["none", "completed", "failed"]
    result: SourceResult | None = None


class ReadConstraints(Contract):
    paths: PathScope
    limits: Limits


@dataclass(frozen=True)
class _Assignment:
    project: Project
    task: Task
    snapshot: Snapshot


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _digest(token: str) -> str:
    return sha256(token.encode("ascii")).hexdigest()


def _resolve(repos: UnitOfWork, identity: AttemptIdentity, provider: str, *, running: bool) -> _Assignment:
    project = repos.projects.get()
    task = repos.tasks.get(identity.task_id)
    snapshot = repos.snapshots.get(identity.snapshot_id)
    attempt = repos.attempts.get(identity.attempt_id)
    valid_states = {ExecutionState.RUNNING} if running else _ISSUABLE_STATES
    if (
        project is None or project.id != identity.project_id or task is None or snapshot is None or attempt is None
        or attempt.task_id != task.id or attempt.snapshot_id != snapshot.id or attempt.state not in valid_states
        or (attempt.provider is not None and attempt.provider != provider)
    ):
        raise GatewayDenied("attempt_scope_unavailable")
    if snapshot.state == "unavailable" or snapshot.overlay_hash is not None:
        raise GatewayDenied("committed_snapshot_required")
    return _Assignment(project, task, snapshot)


def _policy(repos: UnitOfWork, project: Project) -> CompiledPolicy:
    policy = repos.policies.get(project.policy_version)
    if policy is None:
        raise GatewayDenied("policy_unavailable")
    try:
        compiled = compile_policy(policy)
    except ValidationError:
        raise GatewayDenied("policy_invalid") from None
    if not policy.approval_id and any(rule.effect == "allow" for rule in compiled.rules):
        raise GatewayDenied("policy_approval_required")
    return compiled


def _constraints(policy: CompiledPolicy, assignment: _Assignment, role: str, provider: str,
                 requested: tuple[str, ...]) -> ReadConstraints:
    try:
        task_paths = _PATHS.validate_python(assignment.task.planned_paths)
        paths = policy.paths(
            READ_SOURCE.id, role=role, provider=provider, ref=assignment.snapshot.ref,
            task_id=assignment.task.id, task_paths=intersect(task_paths, _PATHS.validate_python(requested)),
        )
    except ValidationError:
        raise GatewayDenied("scope_invalid") from None
    if not paths.allowed:
        raise GatewayDenied("policy_denied")
    return ReadConstraints(paths=paths, limits=policy.limits)


class CapabilityGateway:
    """Local server API. The dispatcher supplies trusted task role and scope."""

    def __init__(self, database: Database, *, clock: Callable[[], datetime] = _now) -> None:
        self._database = database
        self._clock = clock

    @property
    def catalog(self) -> tuple[CapabilityMeta, ...]:
        return (READ_SOURCE,)

    def issue(
        self, selection: Selection, context: TaskContext, *, provider: str = "local", ttl_seconds: int = 300,
    ) -> IssuedCapability:
        """Intersect a model recommendation with approved policy and persisted task scope."""
        identity = context.identity
        with self._database.transaction(identity.project_id) as repos:
            assignment = _resolve(repos, identity, provider, running=False)
            try:
                result = self._issue(repos, selection, context, assignment, provider, ttl_seconds)
            except GatewayDenied as error:
                repos.events.append(
                    "capability.denied", {"attempt_id": str(identity.attempt_id), "reason_code": error.reason_code},
                    snapshot_id=identity.snapshot_id,
                )
                denial = error
            else:
                return result
        raise denial

    def _issue(
        self, repos: UnitOfWork, selection: Selection, context: TaskContext, assignment: _Assignment,
        provider: str, ttl_seconds: int,
    ) -> IssuedCapability:
        if provider != "local":
            raise GatewayDenied("host_unavailable")
        if selection.capability_ids != (READ_SOURCE.id,):
            raise GatewayDenied("capability_unavailable")
        if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 900:
            raise GatewayDenied("ttl_invalid")
        try:
            role = _SELECTOR.validate_python(context.role)
        except ValidationError:
            raise GatewayDenied("scope_invalid") from None
        constraints = _constraints(_policy(repos, assignment.project), assignment, role, provider, context.allowed_paths)
        grant = Grant(
            id=uuid4(), identity=context.identity, capability_ids=(READ_SOURCE.id,),
            allowed_paths=constraints.paths.allowed, argument_constraints={READ_SOURCE.id: constraints.model_dump(mode="json")},
            policy_version=assignment.project.policy_version,
            expires_at=self._clock() + timedelta(seconds=min(ttl_seconds, constraints.limits.max_grant_seconds)),
            state="active",
        )
        secret = token_urlsafe(32)
        repos.grants.add(grant)
        repos.capability_audit.bind(TokenBinding(grant_id=grant.id, token_hash=_digest(secret), role=role, provider=provider))
        repos.events.append(
            "capability.granted", {"attempt_id": str(grant.identity.attempt_id), "grant_id": str(grant.id),
                                   "capability_id": READ_SOURCE.id, "policy_version": grant.policy_version},
            snapshot_id=grant.identity.snapshot_id,
        )
        return IssuedCapability(grant, SecretStr(secret))

    def revoke(self, project_id: UUID, grant_id: UUID) -> bool:
        """Called by the trusted operator service when revoking a grant."""
        with self._database.transaction(project_id) as repos:
            grant = repos.grants.get(grant_id)
            if grant is None or not repos.grants.revoke(grant_id):
                return False
            repos.events.append(
                "capability.revoked", {"grant_id": str(grant.id), "attempt_id": str(grant.identity.attempt_id)},
                snapshot_id=grant.identity.snapshot_id,
            )
            return True

    def invoke(self, project_id: UUID, credential: str, request: ToolRequest) -> Invocation:
        """Authenticate the bearer against its saved grant, authorize, and dispatch."""
        with self._database.transaction(project_id) as repos:
            binding = repos.capability_audit.binding(request.grant_id)
            try:
                supplied = _digest(credential) if isinstance(credential, str) and len(credential) == 43 else ""
            except UnicodeError:
                supplied = ""
            expected = binding.token_hash if binding is not None else "0" * 64
            if not compare_digest(supplied, expected) or binding is None:
                _LOG.warning("Capability invocation rejected: unauthenticated")
                return self._denied("unauthenticated")
            grant = repos.grants.get(binding.grant_id)
            if grant is None:
                return self._denied("unauthenticated")
            attempt_id = grant.identity.attempt_id
            if repos.capability_audit.seen(attempt_id, request.request_id):
                return self._denied("request_replayed")
            result = self._invoke(repos, request, grant, binding)
            self._audit(repos, request, grant, result)
            return result

    def _invoke(self, repos: UnitOfWork, request: ToolRequest, grant: Grant, binding: TokenBinding) -> Invocation:
        try:
            assignment, arguments, max_bytes = self._authorize(repos, request, grant, binding)
        except GatewayDenied as error:
            return self._denied(error.reason_code)
        try:
            result = read_source(assignment.project.repo_root, assignment.snapshot.commit_sha, arguments.path, max_bytes)
        except SourceError as error:
            return Invocation(authorization=Authorization(allowed=True, reason_code=error.code), outcome="failed")
        except (OSError, GitSourceError, UnicodeError):
            return Invocation(authorization=Authorization(allowed=True, reason_code="source_unavailable"), outcome="failed")
        return Invocation(authorization=Authorization(allowed=True, reason_code="allowed"), outcome="completed", result=result)

    def _authorize(
        self, repos: UnitOfWork, request: ToolRequest, grant: Grant, binding: TokenBinding,
    ) -> tuple[_Assignment, ReadSourceArgs, int]:
        if grant.state == "revoked":
            raise GatewayDenied("grant_revoked")
        if grant.state == "expired" or grant.expires_at <= self._clock():
            raise GatewayDenied("grant_expired")
        if binding.provider != "local":
            raise GatewayDenied("host_unavailable")
        assignment = _resolve(repos, grant.identity, binding.provider, running=True)
        if assignment.project.policy_version != grant.policy_version:
            raise GatewayDenied("policy_changed")
        if request.capability_id != READ_SOURCE.id or request.capability_id not in grant.capability_ids:
            raise GatewayDenied("capability_unavailable")
        try:
            issued = ReadConstraints.model_validate(grant.argument_constraints[READ_SOURCE.id])
            arguments = ReadSourceArgs.model_validate(request.arguments)
        except (KeyError, ValidationError):
            raise GatewayDenied("arguments_invalid") from None
        current = _constraints(
            _policy(repos, assignment.project), assignment, binding.role, binding.provider, grant.allowed_paths,
        )
        if not issued.paths.allows(arguments.path) or not current.paths.allows(arguments.path):
            raise GatewayDenied("path_denied")
        max_calls = min(issued.limits.max_calls, current.limits.max_calls)
        if repos.capability_audit.used(grant.identity.attempt_id) >= max_calls:
            raise GatewayDenied("call_budget_exhausted")
        maximum_bytes = min(issued.limits.max_read_bytes, current.limits.max_read_bytes)
        if arguments.max_bytes is not None and arguments.max_bytes > maximum_bytes:
            raise GatewayDenied("argument_limit_exceeded")
        return assignment, arguments, arguments.max_bytes or maximum_bytes

    def _denied(self, code: str) -> Invocation:
        return Invocation(authorization=Authorization(allowed=False, reason_code=code), outcome="none")

    def _audit(self, repos: UnitOfWork, request: ToolRequest, grant: Grant, result: Invocation) -> None:
        entry = ToolAudit(
            attempt_id=grant.identity.attempt_id, request_id=request.request_id, grant_id=grant.id,
            capability_id=READ_SOURCE.id if request.capability_id == READ_SOURCE.id else None,
            decision="allowed" if result.authorization.allowed else "denied", outcome=result.outcome,
            reason_code=result.authorization.reason_code, argument_count=len(request.arguments), timestamp=self._clock(),
        )
        repos.capability_audit.add(entry)
        repos.events.append(
            "tool.invoked" if result.authorization.allowed else "capability.denied",
            entry.model_dump(mode="json"), snapshot_id=grant.identity.snapshot_id,
        )
