"""Deterministic policy prefilter, JEV-style minimum manifest and clarification inbox.

Model and skill output are candidates only. Every decision here is computed from
persisted policy, exact task/snapshot scope, catalog digests and observed grants.
A capability is never authorized because a skill, an MCP response or a model
suggested it.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, ValidationError

from app.capabilities.catalog import Catalog, CatalogEntry, Health, digest, relevance
from app.capabilities.policy import CompiledPolicy, Selector, compile_policy
from app.contracts.domain import (
    BranchRef, CommitSha, Contract, ContentHash, ExecutionState, Nonnegative, Positive, Task, UtcTimestamp,
)
from app.contracts.ports import CapabilityId, Grant, Selection
from app.db import Database, UnitOfWork, WriteConflict
from app.projects.service import ProjectError

ReasonCode = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{2,60}$")]
FailureKind = Literal[
    "tool_denied", "policy_changed", "grant_expired", "grant_revoked", "schema_hash_changed",
    "provider_unavailable", "source_unavailable", "test_failed", "clarification_required", "unknown",
]
Route = Literal["policy", "access", "environment", "task_intent", "manual"]
COOLDOWN_SECONDS = 300


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _redact(value: str, limit: int = 512) -> str:
    from app.cognition.redaction import redact_excerpt
    masked, _ = redact_excerpt(value[:2_048])
    return " ".join(masked.split())[:limit]


class CapabilityScope(Contract):
    project_id: UUID
    task_id: UUID
    snapshot_id: UUID
    ref: BranchRef
    commit_sha: CommitSha
    attempt_id: UUID | None = None
    role: Selector = "operator"
    provider: Selector = "local"


class ManifestEntry(Contract):
    capability_id: CapabilityId
    kind: Literal["native", "mcp", "skill"]
    effect_class: Literal["read", "write", "external", "advisory"]
    purpose: str
    version: str
    input_schema_hash: ContentHash
    health: Health
    required_scopes: tuple[str, ...]
    decision: Literal["selected", "denied"]
    reason_code: ReasonCode
    granted: bool = False
    exposed: bool = False
    used: bool = False
    used_count: Nonnegative = 0
    expires_at: UtcTimestamp | None = None


class ManifestView(Contract):
    scope: CapabilityScope
    policy_version: Positive
    approval_id: UUID | None
    entries: tuple[ManifestEntry, ...]
    selected_ids: tuple[CapabilityId, ...]
    denied_ids: tuple[CapabilityId, ...]
    exposed_ids: tuple[CapabilityId, ...]
    granted_ids: tuple[CapabilityId, ...]
    used_ids: tuple[CapabilityId, ...]
    reason_codes: tuple[ReasonCode, ...]
    content_hash: ContentHash


class CatalogView(Contract):
    scope: CapabilityScope
    policy_version: Positive
    entries: tuple[CatalogEntry, ...]
    granted_ids: tuple[CapabilityId, ...]
    exposed_ids: tuple[CapabilityId, ...]
    used_ids: tuple[CapabilityId, ...]
    reason_codes: tuple[ReasonCode, ...]


class InvocationRecord(Contract):
    request_id: UUID
    grant_id: UUID
    capability_id: CapabilityId | None
    decision: Literal["allowed", "denied"]
    outcome: Literal["completed", "failed", "none"]
    reason_code: ReasonCode
    argument_count: Nonnegative
    timestamp: UtcTimestamp


class InvocationAuditView(Contract):
    scope: CapabilityScope
    grants: tuple[Grant, ...]
    invocations: tuple[InvocationRecord, ...]
    used_by_capability: dict[str, Nonnegative]


class FailureInput(Contract):
    scope: CapabilityScope
    kind: FailureKind
    reason_code: ReasonCode
    detail: Annotated[str, Field(max_length=512)] = ""


class ClarificationRecord(Contract):
    id: UUID
    task_id: UUID
    kind: FailureKind
    reason_code: ReasonCode
    route: Route
    detail: str
    fingerprint: ContentHash
    status: Literal["open", "answered"]
    version: Nonnegative
    created_at: UtcTimestamp
    dedup_count: Positive = 1
    answer: str | None = None
    answer_actor: Selector | None = None
    answered_at: UtcTimestamp | None = None


class ClarificationInboxView(Contract):
    project_id: UUID
    records: tuple[ClarificationRecord, ...]


class AnswerInput(Contract):
    answer: Annotated[str, Field(min_length=1, max_length=512)]
    expected_version: Nonnegative
    actor: Selector = "operator"


class TriageResult(Contract):
    record: ClarificationRecord
    deduplicated: bool
    blocked_task_ids: tuple[UUID, ...]


@dataclass(frozen=True)
class _Context:
    policy_version: Positive
    approval_id: UUID | None
    compiled: CompiledPolicy
    entries: tuple[CatalogEntry, ...]
    grants: tuple[Grant, ...]
    used: dict[str, int]
    invocations: tuple[InvocationRecord, ...]
    task: Task


def _classify(kind: FailureKind, reason_code: ReasonCode) -> Route:
    """Pure, deterministic routing table; no model and no skill text is consulted."""
    if kind == "schema_hash_changed" or kind == "clarification_required":
        return "task_intent"
    if kind == "test_failed":
        return "task_intent" if reason_code.startswith(("test_", "acceptance_")) else "manual"
    if kind in {"grant_revoked", "grant_expired"} or reason_code in {
        "unauthenticated", "path_denied", "call_budget_exhausted", "grant_expired", "grant_revoked",
    }:
        return "access"
    if kind == "provider_unavailable" or reason_code.startswith(("provider_", "host_", "source_", "capability_")):
        return "environment"
    if reason_code.startswith(("policy_", "default_")):
        return "policy"
    return "manual"


def _fingerprint(scope: CapabilityScope, kind: FailureKind, reason_code: ReasonCode) -> ContentHash:
    return sha256("|".join((
        str(scope.project_id), str(scope.task_id), kind, reason_code,
    )).encode("utf-8")).hexdigest()


def _change_task(repos: UnitOfWork, task: Task, action: str, **changes: object) -> Task:
    updated = Task.model_validate({**task.model_dump(), **changes, "version": task.version + 1})
    repos.tasks.update(updated, expected_version=task.version)
    repos.events.append(
        "task.changed", {
            "task_id": str(updated.id), "version": updated.version, "stage": updated.stage.value,
            "execution_state": updated.execution_state.value, "integration_state": updated.integration_state.value,
            "blocker": updated.blocker, "action": action,
        }, run_id=updated.run_id, ref=updated.target_ref,
    )
    return updated


class CapabilityService:
    """Reads exact scope, computes a minimum manifest and records typed decisions."""

    def __init__(
        self, database: Database, *, catalog: Catalog | None = None, clock=None, cooldown_seconds: int = COOLDOWN_SECONDS,
        max_selected: int = 1,
    ) -> None:
        if not 1 <= cooldown_seconds <= 86_400 or not 1 <= max_selected <= 8:
            raise ValueError("Invalid cooldown or manifest size")
        self._database = database
        self._catalog = catalog or Catalog()
        self._clock = clock or _now
        self._cooldown = cooldown_seconds
        self._max_selected = max_selected

    def _context(self, repos: UnitOfWork, scope: CapabilityScope) -> _Context:
        project = repos.projects.get()
        if project is None or project.id != scope.project_id:
            raise ProjectError("project_not_found", "Project does not exist", status=404)
        snapshot = repos.snapshots.get(scope.snapshot_id)
        if (
            snapshot is None or snapshot.project_id != scope.project_id or snapshot.ref != scope.ref
            or snapshot.commit_sha != scope.commit_sha or snapshot.state == "unavailable"
            or snapshot.overlay_hash is not None
        ):
            raise ProjectError("capability_snapshot_unavailable", "Capabilities require the selected committed snapshot", status=409)
        task = repos.tasks.get(scope.task_id)
        if task is None or task.project_id != scope.project_id or task.target_ref != scope.ref:
            raise ProjectError("capability_task_out_of_scope", "Task does not belong to the selected branch", status=409)
        policy = repos.policies.get(project.policy_version)
        if policy is None:
            raise ProjectError("capability_policy_unavailable", "The active policy is unavailable", status=409)
        try:
            compiled = compile_policy(policy)
        except ValidationError:
            raise ProjectError("capability_policy_invalid", "The active policy is invalid", status=409) from None
        grants = tuple(
            grant for grant in repos.grants.list()
            if grant.identity.project_id == scope.project_id and grant.identity.task_id == scope.task_id
            and (scope.attempt_id is None or grant.identity.attempt_id == scope.attempt_id)
        )
        used: dict[str, int] = {}
        invocations: list[InvocationRecord] = []
        seen_requests: set[UUID] = set()
        for grant in grants:
            for entry in repos.capability_audit.for_attempt(grant.identity.attempt_id):
                if entry.request_id in seen_requests:
                    continue
                seen_requests.add(entry.request_id)
                record = InvocationRecord(
                    request_id=entry.request_id, grant_id=entry.grant_id, capability_id=entry.capability_id,
                    decision=entry.decision, outcome=entry.outcome, reason_code=entry.reason_code,
                    argument_count=entry.argument_count, timestamp=entry.timestamp,
                )
                if record not in invocations:
                    invocations.append(record)
                if entry.decision == "allowed" and entry.capability_id is not None:
                    used[entry.capability_id] = used.get(entry.capability_id, 0) + 1
        invocations.sort(key=lambda item: (item.timestamp, str(item.request_id)))
        return _Context(
            policy_version=project.policy_version, approval_id=policy.approval_id, compiled=compiled,
            entries=self._catalog.entries(), grants=grants, used=used,
            invocations=tuple(invocations), task=task,
        )

    def _valid_grant(self, context: _Context, capability_id: str, now: datetime) -> Grant | None:
        for grant in context.grants:
            if capability_id not in grant.capability_ids:
                continue
            if grant.state == "active" and grant.expires_at > now:
                return grant
        return None

    def _grant_reason(self, context: _Context, capability_id: str, now: datetime) -> str | None:
        invalid: str | None = None
        for grant in context.grants:
            if capability_id not in grant.capability_ids:
                continue
            if grant.state == "active" and grant.expires_at > now and grant.policy_version == context.policy_version:
                return None
            if grant.state == "expired" or (grant.state == "active" and grant.expires_at <= now):
                invalid = "grant_expired"
            elif grant.state == "revoked" and invalid is None:
                invalid = "grant_revoked"
            elif grant.policy_version != context.policy_version and invalid is None:
                invalid = "policy_changed"
        return invalid

    def _build(
        self, scope: CapabilityScope, *, recommendation: Selection | None = None,
        pins: dict[str, str] | None = None,
    ) -> tuple[ManifestView, tuple[CatalogEntry, ...]]:
        with self._database.read(scope.project_id) as repos:
            context = self._context(repos, scope)
            now = self._clock()
            approved = context.approval_id is not None or not any(
                rule.effect == "allow" for rule in context.compiled.rules
            )
            requested = frozenset(recommendation.capability_ids) if recommendation else frozenset()
            pins = pins or {}
            scored: list[tuple[int, int, str, CatalogEntry, str | None]] = []
            for entry in context.entries:
                reason = self._denial_reason(entry, scope, context, approved, pins, now)
                if reason is None:
                    hits = relevance(entry, f"{context.task.title} {' '.join(context.task.acceptance)}")
                    scored.append((1 if entry.id in requested else 0, hits, entry.id, entry, None))
                else:
                    scored.append((0, 0, entry.id, entry, reason))
            scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
            chosen: set[str] = set()
            for recommended, hits, _, entry, _ in scored:
                if (recommended or hits > 0) and len(chosen) < self._max_selected:
                    chosen.add(entry.id)
            entries: list[ManifestEntry] = []
            for _, _, _, entry, reason in scored:
                if reason is None:
                    reason = None if entry.id in chosen else "not_selected"
                grant = self._valid_grant(context, entry.id, now)
                used_count = context.used.get(entry.id, 0)
                exposed = reason is None and entry.kind != "skill" and scope.provider == "local"
                if exposed and grant is not None and used_count >= context.compiled.limits.max_calls:
                    reason, exposed = "budget_exhausted", False
                decision = "selected" if reason is None else "denied"
                entries.append(ManifestEntry(
                    capability_id=entry.id, kind=entry.kind, effect_class=entry.effect_class,
                    purpose=entry.purpose, version=entry.version, input_schema_hash=entry.input_schema_hash,
                    health=entry.health, required_scopes=entry.required_scopes,
                    decision=decision, reason_code=reason or "selected",
                    granted=grant is not None, exposed=exposed, used=used_count > 0, used_count=used_count,
                    expires_at=grant.expires_at if grant else None,
                ))
        entries.sort(key=lambda item: item.capability_id)
        selected = tuple(item.capability_id for item in entries if item.decision == "selected")
        denied = tuple(item.capability_id for item in entries if item.decision == "denied")
        exposed = tuple(item.capability_id for item in entries if item.exposed)
        granted = tuple(item.capability_id for item in entries if item.granted)
        used = tuple(item.capability_id for item in entries if item.used)
        reasons = tuple(sorted({item.reason_code for item in entries if item.decision == "denied"}))
        payload = {
            "scope": scope.model_dump(mode="json"), "policy_version": context.policy_version,
            "selected": list(selected), "denied": list(denied), "exposed": list(exposed),
            "granted": list(granted), "used": list(used), "reason_codes": list(reasons),
        }
        view = ManifestView(
            scope=scope, policy_version=context.policy_version, approval_id=context.approval_id,
            entries=tuple(entries), selected_ids=selected, denied_ids=denied, exposed_ids=exposed,
            granted_ids=granted, used_ids=used, reason_codes=reasons, content_hash=digest(payload),
        )
        return view, context.entries

    def _denial_reason(
        self, entry: CatalogEntry, scope: CapabilityScope, context: _Context,
        approved: bool, pins: dict[str, str], now: datetime,
    ) -> str | None:
        if scope.provider != "local":
            return "host_unavailable"
        if entry.kind == "skill" or entry.effect_class == "advisory":
            return "advisory_only"
        if entry.health in {"unavailable", "unconfigured"}:
            return "capability_unhealthy"
        if entry.health == "review_required":
            return "review_required"
        if entry.health == "disabled":
            return "capability_disabled"
        if not approved:
            return "policy_approval_required"
        if entry.id in pins and pins[entry.id] != entry.input_schema_hash:
            return "schema_hash_changed"
        invalid = self._grant_reason(context, entry.id, now)
        if invalid is not None:
            return invalid
        rules = [
            rule for rule in context.compiled.rules
            if rule.matches(
                entry.id, role=scope.role, provider=scope.provider, ref=scope.ref, task_id=scope.task_id,
            )
        ]
        if any(rule.effect == "deny" and not rule.paths for rule in rules):
            return "policy_denied"
        if not any(rule.effect == "allow" for rule in rules):
            return "default_deny"
        if "source:read" in entry.required_scopes:
            paths = context.compiled.paths(
                entry.id, role=scope.role, provider=scope.provider, ref=scope.ref, task_id=scope.task_id,
                task_paths=context.task.planned_paths,
            )
            if not paths.allowed:
                return "scope_denied"
        return None

    def _audit_exposure(self, scope: CapabilityScope, view: ManifestView) -> None:
        with self._database.transaction(scope.project_id) as repos:
            recent = repos.events.after(0, limit=1_000)
            for event in recent:
                payload = event.payload
                if event.kind == "capability.selected" and payload.get("manifest_hash") == view.content_hash:
                    if (self._clock() - event.timestamp).total_seconds() < self._cooldown:
                        return
            repos.events.append(
                "capability.selected", {
                    "action": "exposed", "manifest_hash": view.content_hash,
                    "selected_ids": list(view.selected_ids), "denied_ids": list(view.denied_ids),
                    "exposed_ids": list(view.exposed_ids), "granted_ids": list(view.granted_ids),
                    "used_ids": list(view.used_ids), "reason_codes": list(view.reason_codes),
                    "role": scope.role, "provider": scope.provider,
                }, ref=scope.ref, snapshot_id=scope.snapshot_id, timestamp=self._clock(),
            )

    def catalog_view(self, scope: CapabilityScope) -> CatalogView:
        view, entries = self._build(scope)
        return CatalogView(
            scope=scope, policy_version=view.policy_version, entries=entries,
            granted_ids=view.granted_ids, exposed_ids=view.exposed_ids, used_ids=view.used_ids,
            reason_codes=view.reason_codes,
        )

    def manifest(
        self, scope: CapabilityScope, *, recommendation: Selection | None = None,
        expected_schema_hashes: dict[str, str] | None = None,
    ) -> ManifestView:
        view, _ = self._build(scope, recommendation=recommendation, pins=expected_schema_hashes)
        self._audit_exposure(scope, view)
        return view

    def invocation_audit(self, scope: CapabilityScope) -> InvocationAuditView:
        with self._database.read(scope.project_id) as repos:
            context = self._context(repos, scope)
            return InvocationAuditView(
                scope=scope, grants=context.grants, invocations=context.invocations,
                used_by_capability=dict(context.used),
            )

    def _records(self, repos: UnitOfWork) -> dict[UUID, ClarificationRecord]:
        records: dict[UUID, ClarificationRecord] = {}
        for event in repos.events.after(0, limit=1_000):
            payload = dict(event.payload)
            if event.kind == "clarification.created":
                try:
                    record = ClarificationRecord.model_validate({
                        key: value for key, value in payload.items() if key in ClarificationRecord.model_fields
                    })
                except ValidationError:
                    continue
                records[record.id] = record
            elif event.kind == "clarification.answered":
                clarification_id = payload.get("clarification_id")
                try:
                    target = UUID(str(clarification_id))
                except (TypeError, ValueError):
                    continue
                current = records.get(target)
                if current is None:
                    continue
                try:
                    answer = ClarificationRecord.model_validate({**current.model_dump(), **{
                        key: value for key, value in payload.items() if key in ClarificationRecord.model_fields
                        and key != "id"
                    }})
                except ValidationError:
                    continue
                records[target] = answer
        return records

    def clarifications(self, project_id: UUID, *, task_id: UUID | None = None) -> ClarificationInboxView:
        with self._database.read(project_id) as repos:
            records = tuple(sorted(
                (record for record in self._records(repos).values() if task_id is None or record.task_id == task_id),
                key=lambda item: (item.created_at, str(item.id)), reverse=True,
            ))
            return ClarificationInboxView(project_id=project_id, records=records)

    def triage(self, request: FailureInput) -> TriageResult:
        scope = request.scope
        fingerprint = _fingerprint(scope, request.kind, request.reason_code)
        detail = _redact(request.detail)
        now = self._clock()
        with self._database.transaction(scope.project_id) as repos:
            self._context(repos, scope)  # exact scope before any write
            records = self._records(repos)
            prior = next(
                (record for record in records.values() if record.fingerprint == fingerprint
                 and (now - record.created_at).total_seconds() < self._cooldown), None,
            )
            if prior is not None:
                deduplicated = prior.model_copy(update={"dedup_count": prior.dedup_count + 1})
                return TriageResult(record=deduplicated, deduplicated=True, blocked_task_ids=())
            clarification_id = uuid4()
            route = _classify(request.kind, request.reason_code)
            blocker = f"Clarification {clarification_id} required: {route}"
            record = ClarificationRecord(
                id=clarification_id, task_id=scope.task_id, kind=request.kind, reason_code=request.reason_code,
                route=route, detail=detail, fingerprint=fingerprint, status="open", version=1,
                created_at=now, dedup_count=1,
            )
            repos.events.append(
                "clarification.created", {
                    **record.model_dump(mode="json"), "attempt_id": str(scope.attempt_id) if scope.attempt_id else None,
                }, ref=scope.ref, snapshot_id=scope.snapshot_id, timestamp=now,
            )
            task = repos.tasks.get(scope.task_id)
            blocked: tuple[UUID, ...] = ()
            if task is not None and task.execution_state != ExecutionState.BLOCKED:
                _change_task(
                    repos, task, "clarification_required", execution_state=ExecutionState.BLOCKED, blocker=blocker,
                )
                blocked = (task.id,)
            return TriageResult(record=record, deduplicated=False, blocked_task_ids=blocked)

    def answer(self, project_id: UUID, clarification_id: UUID, request: AnswerInput) -> ClarificationRecord:
        now = self._clock()
        with self._database.transaction(project_id) as repos:
            current = self._records(repos).get(clarification_id)
            if current is None:
                raise ProjectError("clarification_not_found", "Clarification does not exist", status=404)
            if current.status == "answered" or current.version != request.expected_version:
                raise WriteConflict("Clarification answer version changed")
            answer = _redact(request.answer)
            updated = current.model_copy(update={
                "status": "answered", "version": current.version + 1, "answer": answer,
                "answer_actor": request.actor, "answered_at": now,
            })
            repos.events.append(
                "clarification.answered", {
                    "clarification_id": str(clarification_id), "id": str(clarification_id),
                    "task_id": str(current.task_id), "status": updated.status, "version": updated.version,
                    "answer": answer, "answer_actor": request.actor, "answered_at": now.isoformat(),
                }, timestamp=now,
            )
            task = repos.tasks.get(current.task_id)
            blocker = f"Clarification {clarification_id} required: {current.route}"
            if task is not None and task.execution_state == ExecutionState.BLOCKED and task.blocker == blocker:
                _change_task(
                    repos, task, "clarification_answered", execution_state=ExecutionState.READY, blocker=None,
                )
            return updated
