"""Native Codex worker grants. The process keeps the bearer, never the provider."""

from datetime import datetime, timedelta, timezone
from hmac import compare_digest
from secrets import token_urlsafe
from typing import Literal
from uuid import UUID, uuid4, uuid5

from pydantic import Field, StrictBool, ValidationError

from app.capabilities.gateway import _digest
from app.contracts.domain import ContentHash, Contract, Positive, UtcTimestamp
from app.contracts.ports import AttemptIdentity, Grant
from app.db import Policy
from app.db.capability_audit import TokenBinding, ToolAudit
from app.knowledge.graph_types import IndexGraphRequest
from app.projects.service import ProjectService

from .local import Blocked

PROVIDER = "codex-repository"
READS = ("read-source", "request-source")


def now():
    return datetime.now(timezone.utc)


class RepositoryLimits(Contract):
    enabled: StrictBool = True
    skills: StrictBool = True
    extra_reads: int = Field(default=24, strict=True, ge=0, le=24)
    minutes: int = Field(default=40, strict=True, ge=5, le=40)


def policy(repos):
    current = repos.projects.get()
    item = max(repos.policies.list(), key=lambda p: p.version)
    if item.version == current.policy_version and not item.rules:
        if not item.limits:
            return item.version, RepositoryLimits()
        if set(item.limits) == {"repository"} and item.approval_id:
            try:
                return item.version, RepositoryLimits.model_validate(item.limits["repository"])
            except ValidationError:
                pass
    raise Blocked("Repository runs are disabled under custom capability policies.")


class AccessCommand(IndexGraphRequest):
    action: Literal["inspect", "revoke", "update", "probe"]
    expected_version: Positive | None = None
    limits: RepositoryLimits | None = None
    grant_id: UUID | None = None


class GrantInfo(Contract):
    id: UUID
    task: UUID
    attempt: UUID
    title: str
    provider: str
    status: Literal["active", "closed", "expired", "revoked", "invalidated"]
    policy_version: Positive
    expires_at: UtcTimestamp
    selected: tuple[str, ...]
    granted: tuple[str, ...]
    exposed: tuple[str, ...]
    used: tuple[str, ...]
    skills: dict[str, ContentHash]
    reads: int
    read_limit: int
    denials: tuple[str, ...]
    reason: str


class PolicyRevision(Contract):
    version: Positive
    created_at: UtcTimestamp
    limits: RepositoryLimits


class LocalTool(Contract):
    name: str
    available: bool
    detail: str
    version: str | None = None


def _probe():
    """User-initiated local checks. Do not expose stdout, configuration or account identifiers."""
    import os
    import re
    import subprocess
    from tempfile import TemporaryDirectory
    from .harnesses import _call, _ENV
    from .local import local_docker

    def version(data):
        match = re.search(rb"\b(\d{1,4}\.\d{1,4}\.\d{1,4})\b", data[:200])
        return match[1].decode("ascii") if match else None

    results = []
    client = None
    try:
        with TemporaryDirectory() as folder:
            env = {k: v for k, v in os.environ.items() if k.upper() in _ENV}
            client = version(_call("codex", ["--version"], folder, env).stdout)
            login = _call("codex", ["login", "status"], folder, env)
            signed_in = b"logged in using chatgpt" in (login.stdout + login.stderr).lower()
            results.append(LocalTool(name="Codex", version=client, available=signed_in,
                                     detail="ChatGPT signed in" if signed_in else "ChatGPT sign-in required"))
    except (OSError, Blocked):
        results.append(LocalTool(name="Codex", version=client, available=False, detail="Check client and sign-in"))
    try:
        with local_docker() as docker:
            server = subprocess.run([*docker, "version", "--format", "{{.Server.Version}}"], timeout=8,
                                    capture_output=True, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            results.append(LocalTool(name="Docker", version=version(server.stdout),
                                     available=True, detail="Local engine connected"))
    except (OSError, Blocked, subprocess.SubprocessError):
        results.append(LocalTool(name="Docker", available=False, detail="Local engine unavailable"))
    return tuple(results)


class AccessView(Contract):
    version: Positive
    limits: RepositoryLimits
    grants: tuple[GrantInfo, ...]
    history: tuple[PolicyRevision, ...]
    pending: int
    tools: tuple[LocalTool, ...] = ()


def _status(repos, grant):
    if grant.state == "revoked":
        return "revoked"
    attempt = repos.attempts.get(grant.identity.attempt_id)
    if (attempt.state not in ("running", "paused") or
            attempt.state == "paused" and not repos.workers.load(attempt.id)):
        return "closed"
    if grant.policy_version != repos.projects.get().policy_version:
        return "invalidated"
    if grant.state == "expired" or grant.expires_at <= now():
        return "expired"
    return "active"


def _info(repos, grant):
    identity = grant.identity
    details = grant.argument_constraints["repository"]
    entries = repos.capability_audit.for_attempt(identity.attempt_id)
    records = [row for row in entries if row.grant_id == grant.id]
    exposed = any(row.reason_code == "turn_accepted" for row in records)
    return GrantInfo(
        id=grant.id, task=identity.task_id, attempt=identity.attempt_id,
        title=repos.tasks.get(identity.task_id).title, provider=PROVIDER, status=_status(repos, grant),
        policy_version=grant.policy_version, expires_at=grant.expires_at, selected=details["selected"],
        granted=grant.capability_ids, exposed=grant.capability_ids if exposed else (),
        used=tuple(dict.fromkeys(r.capability_id for r in records if r.outcome == "completed" and r.capability_id)),
        skills=details["skills"], reason=details["reason"], read_limit=details["extra_reads"],
        reads=sum(r.capability_id in READS and r.outcome == "completed" for r in records),
        denials=tuple(dict.fromkeys(r.reason_code for r in records if r.decision == "denied")))


def _update(repos, project, command, version, limits):
    if not command.limits or command.expected_version != version:
        raise Blocked("Project permissions changed. Reload before saving.")
    if any(a.provider == PROVIDER and a.state in ("queued", "running", "paused")
           for a in repos.attempts.list()):
        raise Blocked("Stop active Codex runs and resolve pending reviews or questions before editing permissions.")
    if command.limits == limits:
        return
    revision = Policy(project_id=project, version=version + 1, rules=(), approval_id=uuid4(), created_at=now(),
                      limits={"repository": command.limits.model_dump(mode="json")})
    repos.policies.add(revision)
    repos.projects.activate_policy(revision.version, expected_version=version)
    for entry in repos.workers.queue():
        repos.workers.discard(entry.task_id)
        task = repos.tasks.get(entry.task_id)
        repos.events.append("task.changed", dict(task_id=str(entry.task_id), action="policy_changed"),
                            ref=task.target_ref)
    repos.events.append("capability.revoked", dict(previous_version=version, policy_version=revision.version,
                                                  reason_code="policy_replaced"))


def manage_access(db, project, command):
    ProjectService(db).board(project, command.snapshot_id, command.ref, command.commit_sha)
    tools = _probe() if command.action == "probe" else ()
    transaction = db.read if command.action in ("inspect", "probe") else db.transaction
    with transaction(project) as repos:
        version, limits = policy(repos)
        if command.action == "update":
            _update(repos, project, command, version, limits)
            version, limits = policy(repos)
        if command.action == "revoke":
            grant = repos.grants.get(command.grant_id) if command.grant_id else None
            if (not grant or "repository" not in grant.argument_constraints
                    or grant.identity.snapshot_id != command.snapshot_id or _status(repos, grant) != "active"
                    or not repos.grants.revoke(grant.id)):
                raise Blocked("Select an active worker grant on this revision.")
            repos.events.append("capability.revoked", dict(grant_id=str(grant.id),
                attempt_id=str(grant.identity.attempt_id)), snapshot_id=command.snapshot_id)
        grants = tuple(_info(repos, g) for g in repos.grants.recent(command.snapshot_id)
                       if "repository" in g.argument_constraints)
        history = tuple(PolicyRevision(version=p.version, created_at=p.created_at,
                                       limits=RepositoryLimits.model_validate(p.limits.get("repository", {})))
                        for p in reversed(repos.policies.list()[-20:]) if not p.rules and (
                            not p.limits or "repository" in p.limits))
        return AccessView(version=version, limits=limits, grants=grants, history=history,
                          pending=len(repos.workers.queue()), tools=tools)


def pending_problem(repos, attempt_id, timestamp):
    grants = repos.grants.for_attempt(attempt_id)
    if len(grants) != 1 or grants[0].state != "active":
        return "Worker access revoked or unavailable"
    if timestamp >= grants[0].expires_at.timestamp():
        return "Clarification deadline expired"
    return None


def require_live(repos, attempt_id):
    grants = repos.grants.for_attempt(attempt_id)
    if len(grants) != 1 or _status(repos, grants[0]) != "active":
        raise Blocked("Worker access expired or was revoked.")


class WorkerAccess:
    """Issue once under the attempt lock. Rotation never renews or expands a grant."""

    def __init__(self, db, task, attempt, version, routing, skills, saved):
        self.db = db
        self.task = task
        self._token = token_urlsafe(32)
        identity = AttemptIdentity(project_id=task.project_id, task_id=task.id,
                                   attempt_id=attempt.id, snapshot_id=attempt.snapshot_id)
        with db.transaction(task.project_id) as repos:
            current, limits = policy(repos)
            if (current != version or not limits.enabled or not limits.skills and skills
                    or repos.tasks.get(task.id) != task or task.harness != "codex"
                    or repos.attempts.get(attempt.id).state != "running" or attempt.provider != PROVIDER
                    or repos.snapshots.get(attempt.snapshot_id).ref != task.target_ref):
                raise Blocked("Worker scope or policy changed before granting access.")
            capabilities = ["repository-context"]
            if limits.extra_reads:
                capabilities.append("request-source")
                if "read_source" in routing["tools"]:
                    capabilities.append("read-source")
            if skills:
                capabilities.append("project-skills")
            constraints = dict(selected=capabilities, reason=routing["reason"], extra_reads=limits.extra_reads,
                               skills={path: item["hash"] for path, item in skills.items()})
            existing = repos.grants.for_attempt(attempt.id)
            if saved:
                if (len(existing) != 1 or str(existing[0].id) != saved.get("grant")
                        or existing[0].identity != identity or existing[0].policy_version != version
                        or existing[0].argument_constraints != {"repository": constraints}
                        or tuple(capabilities) != existing[0].capability_ids):
                    raise Blocked("The saved worker permission scope changed. Retry this task.")
                grant, = existing
                if _status(repos, grant) != "active":
                    raise Blocked("Worker access expired or was revoked.")
            else:
                if existing:
                    raise Blocked("This worker already received a grant.")
                grant = Grant(id=uuid4(), identity=identity, capability_ids=capabilities, allowed_paths=(),
                              argument_constraints={"repository": constraints}, policy_version=version,
                              expires_at=attempt.created_at + timedelta(minutes=limits.minutes), state="active")
                repos.events.append("capability.selected", dict(attempt_id=str(attempt.id),
                    capability_ids=capabilities, reason=routing["reason"]), snapshot_id=identity.snapshot_id)
                repos.grants.add(grant)
                repos.events.append("capability.granted", dict(attempt_id=str(attempt.id), grant_id=str(grant.id),
                    capability_ids=capabilities, policy_version=version), snapshot_id=identity.snapshot_id)
            binding = TokenBinding(grant_id=grant.id, token_hash=_digest(self._token),
                                   role="worker", provider=PROVIDER)
            if saved:
                repos.capability_audit.rotate(binding)
            else:
                repos.capability_audit.bind(binding)
                checkpoint = repos.workers.load(attempt.id)
                if checkpoint and checkpoint.get("followup"):
                    repos.workers.save(attempt, {**checkpoint, "grant": str(grant.id)})
            self.grant = grant

    def _deny(self, repos, capability, count):
        grant = repos.grants.get(self.grant.id)
        binding = repos.capability_audit.binding(self.grant.id)
        if (not grant or not binding or binding.provider != PROVIDER or binding.role != "worker"
                or not compare_digest(binding.token_hash, _digest(self._token))):
            return "unauthenticated"
        status = _status(repos, grant)
        if status != "active":
            return "grant_" + status
        attempt = repos.attempts.get(grant.identity.attempt_id)
        if (grant != self.grant or repos.tasks.get(self.task.id) != self.task
                or attempt.state != "running" or attempt.provider != PROVIDER
                or repos.runs.get(self.task.run_id).state not in ("ready", "running")
                or policy(repos)[0] != grant.policy_version):
            return "scope_changed"
        if capability not in grant.capability_ids:
            return "capability_denied"
        if capability in READS:
            used = sum(item.capability_id in READS and item.outcome == "completed"
                       for item in repos.capability_audit.for_attempt(attempt.id))
            if used + count > grant.argument_constraints["repository"]["extra_reads"]:
                return "read_limit"
        return None

    def check(self, capability="repository-context", *, count=1, accepted=False, invalid=False):
        identity = self.grant.identity
        with self.db.transaction(identity.project_id) as repos:
            denial = self._deny(repos, capability, count)
            if not denial and invalid:
                denial = "path_denied"
            if not denial and not accepted and capability not in READS:
                return
            for _ in range(1 if denial else count):
                request_id = uuid5(self.grant.id, "accepted") if accepted and not denial else uuid4()
                if repos.capability_audit.seen(identity.attempt_id, request_id):
                    continue
                entry = ToolAudit(attempt_id=identity.attempt_id, request_id=request_id, grant_id=self.grant.id,
                                  capability_id=capability, decision="denied" if denial else "allowed",
                                  outcome="none" if denial else "completed",
                                  reason_code=denial or ("turn_accepted" if accepted else "allowed"),
                                  argument_count=0 if accepted else 1, timestamp=now())
                repos.capability_audit.add(entry)
                repos.events.append("capability.denied" if denial else "tool.invoked",
                                    entry.model_dump(mode="json"), snapshot_id=identity.snapshot_id)
        if denial:
            raise Blocked("Worker access denied: " + denial.replace("_", " ") + ".")
