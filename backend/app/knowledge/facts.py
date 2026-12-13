"""Scoped intentional and operational records backed by immutable source evidence."""

from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import Literal
from uuid import UUID, uuid4, uuid5

from pydantic import Field

from app.cognition.redaction import redact_excerpt
from app.contracts.domain import ContentHash, Contract, Evidence, FactStatus, GraphRecord, Snapshot, UtcTimestamp
from app.contracts.ports import FactCandidate
from app.db import Entity
from app.projects.service import ProjectError, ProjectService

from .extraction import ExtractionWorker
from .graph_types import IndexGraphRequest
from .intake import KnowledgeIntake
from .types import KnowledgeSubmission

Visibility = Literal["revision", "project"]


class Decision(IndexGraphRequest):
    topic: str = Field(min_length=1, max_length=100)
    text: str = Field(min_length=1, max_length=1600)
    visibility: Visibility = "revision"
    previous_id: UUID | None = None
    retract: bool = False


class Fact(Contract):
    id: UUID
    evidence_id: UUID
    origin: UUID
    visibility: Visibility
    layer: Literal["intentional", "operational"]
    predicate: str
    status: FactStatus
    topic: str
    text: str
    created_at: UtcTimestamp
    task_id: UUID | None = None
    attempt_id: UUID | None = None
    previous_id: UUID | None = None


class Facts(Contract):
    scope: Snapshot
    revision: ContentHash
    facts: tuple[Fact, ...]
    history: tuple[Fact, ...]
    candidates: tuple[FactCandidate, ...] = ()


def clean(value: str) -> str:
    return redact_excerpt("".join(c for c in value if c in "\n\t" or c.isprintable()))[0].strip()


def _record(repos, evidence, predicate, topic, text, *, key, status, layer="intentional", shared=False,
            task_id=None, attempt_id=None, previous=None, created=None, approval=None):
    project = evidence.project_id
    subject = uuid5(project, "fact:" + key)
    identity = uuid5(evidence.id, predicate + ":" + key)
    if repos.graph.get(identity):
        return
    if not repos.entities.get(subject):
        repos.entities.add(Entity(id=subject, project_id=project, kind="fact", canonical_key=key))
    record = GraphRecord(
        project_id=project, id=identity, subject_id=subject, layer=layer, predicate=predicate,
        snapshot_id=None if shared else evidence.snapshot_id,
        approved_decision_id=evidence.source_id if shared else None, evidence_ids=(evidence.id,),
        revision=previous.revision + 1 if previous else 1, supersedes_id=previous.id if previous else None,
        status=status, value=dict(topic=clean(topic)[:200], text=clean(text)[:2400],
                                  origin=str(evidence.snapshot_id), task_id=str(task_id) if task_id else None,
                                  attempt_id=str(attempt_id) if attempt_id else None,
                                  created_at=(created or datetime.now(timezone.utc)).isoformat()))
    repos.graph.add(record)
    if layer == "intentional" and status in ("verified", "retracted"):
        for receipt in repos.contexts.invalidate(record.snapshot_id, task_id):
            repos.events.append("context.invalidated", dict(
                manifest_id=str(receipt.id), attempt_id=str(receipt.attempt_id), reason="intent_changed"),
                snapshot_id=receipt.snapshot_id)
    repos.events.append("knowledge.fact.changed", dict(
        fact_id=str(identity), evidence_id=str(evidence.id), layer=layer, status=status,
        visibility="project" if shared else "revision",
        supersedes_id=str(previous.id) if previous else None,
        **({"approval": approval} if approval else {})), snapshot_id=record.snapshot_id)


def effective(repos, scope):
    records = repos.graph.facts(scope.id)
    superseded = {r.supersedes_id for r in records if r.supersedes_id}
    active, history = [], []
    topics = defaultdict(set)
    for r in records:
        if not isinstance(r.value, dict) or not {"topic", "text", "origin", "created_at"} <= r.value.keys():
            continue
        fact = Fact(id=r.id, status="superseded" if r.id in superseded else r.status, predicate=r.predicate,
                    layer=r.layer, visibility="revision" if r.snapshot_id else "project",
                    evidence_id=r.evidence_ids[0], previous_id=r.supersedes_id, **r.value)
        if fact.status in ("superseded", "retracted"):
            history.append(fact)
        else:
            if fact.predicate == "intent.decision":
                topics[fact.topic.casefold()].add(fact.text)
            active.append(fact)
    active = [f.model_copy(update={"status": FactStatus.DISPUTED})
              if f.predicate == "intent.decision" and len(topics[f.topic.casefold()]) > 1 else f for f in active]
    def order(fact):
        return fact.created_at, fact.id
    revision = sha256("".join(sorted(str(r.id) for r in records)).encode()).hexdigest()
    return Facts(scope=scope, revision=revision, facts=sorted(active, key=order, reverse=True),
                 history=sorted(history, key=order, reverse=True))


def record_requirement(repos, scope, plan, task):
    if not plan.approved_at or plan.state != "approved" or task.target_ref != scope.ref:
        raise ValueError("Requirements must come from the approved branch input")
    content = json.dumps([task.title, *task.acceptance], ensure_ascii=False).encode("utf8")
    evidence = Evidence(id=uuid5(scope.id, "requirement:" + str(task.id)), project_id=scope.project_id,
                        snapshot_id=scope.id, kind="decision", source_id=plan.id,
                        content_hash=sha256(content).hexdigest())
    repos.evidence.add(evidence)
    _record(repos, evidence, "intent.requirement", task.title, "\n".join(task.acceptance),
            key="task:" + str(task.id), status="verified", task_id=task.id, created=plan.approved_at)


def record_clarification(repos, evidence, task, attempt, decision):
    _record(repos, evidence, "intent.clarification", decision["question"], decision["answer"],
            key="clarification:" + str(attempt.id), status="verified", task_id=task.id, attempt_id=attempt.id)


def record_check(db, project, scope, task, attempt, report):
    passed = report["kind"] == "repository_check"
    if passed:
        steps = ", ".join(str(c.get("step", "focused test")) for c in report["checks"])
        summary = f"{steps} passed after {report['repairs']} repairs. Candidate {report['content'][:12]}."
    else:
        summary = f"Turn {report['turn']}. {report['reason']}"
        if "exit_code" in report:
            summary += f" Exit code {report['exit_code']}."
    with db.transaction(project) as repos:
        recorded = KnowledgeIntake(db, project).record(repos, KnowledgeSubmission(
            snapshot_id=scope.snapshot_id, ref=scope.ref, kind="log", task_id=task.id, attempt_id=attempt.id,
            content=json.dumps(report, sort_keys=True)))
        _record(repos, recorded.evidence, "check.passed" if passed else "check.failed", task.title, summary,
                key="check:" + str(attempt.id), layer="operational", status="observed", task_id=task.id,
                attempt_id=attempt.id, created=recorded.original.created_at)
        return recorded


class FactService:
    def __init__(self, db):
        self.db = db
        self.projects = ProjectService(db)

    def scope(self, repos, command):
        project = repos.projects.get()
        if not project:
            raise ProjectError("project_not_found", "Project does not exist", status=404)
        scope = self.projects._board_snapshot(repos, project, command.snapshot_id, command.ref, command.commit_sha)
        if scope.overlay_hash or scope.state == "unavailable":
            raise ProjectError("snapshot_changed", "Select an available committed branch.")
        if not repos.snapshots.get(scope.id):
            repos.snapshots.add(scope)
        return scope

    def get(self, project, command):
        with self.db.transaction(project) as repos:
            scope = self.scope(repos, command)
        # Bound local extraction work and hold no writer lock while parsing.
        worker = ExtractionWorker(self.db, project)
        for _ in range(8):
            if not worker.run_next(scope.id, allowed_predicates=(
                    "requirement", "constraint", "status", "decision", "error", "dependency")):
                break
        with self.db.read(project) as repos:
            current = self.scope(repos, command)
            candidates = []
            for result in repos.extractions.for_snapshot(scope.id):
                if not result.outcome.candidates:
                    continue
                note = repos.notes.get(scope.id, result.note_id)
                if note and note.kind == "note" and note.content_hash == result.content_hash:
                    candidates.extend(c for c in result.outcome.candidates if c.evidence_id == note.evidence_id)
            return effective(repos, current).model_copy(update={"candidates": tuple(candidates[:100])})

    def decide(self, project, command):
        topic = " ".join(command.topic.split())
        text = command.text.strip()
        if (not topic or not text or clean(topic) != topic or clean(text) != text
                or redact_excerpt(topic)[1] or redact_excerpt(text)[1]):
            raise ProjectError("intent_restricted", "Enter a topic and decision without sensitive values.")
        with self.db.transaction(project) as repos:
            scope = self.scope(repos, command)
            shared = command.visibility == "project"
            key = "decision:" + topic.casefold()
            subject = uuid5(project, "fact:" + key)
            previous = max((r for r in repos.graph.facts(scope.id)
                            if r.predicate == "intent.decision" and r.subject_id == subject
                            and (r.snapshot_id is None) == shared), key=lambda r: r.revision, default=None)
            if (previous.id if previous else None) != command.previous_id or (
                    command.retract and (not previous or previous.status == "retracted")):
                raise ProjectError("intent_changed", "This decision changed. Review its current version first.")
            original = KnowledgeIntake(self.db, project).record(repos, KnowledgeSubmission(
                snapshot_id=scope.id, ref=scope.ref, kind="decision", source_key="operator:" + str(uuid4()),
                content=json.dumps(dict(topic=topic, text=text, visibility=command.visibility,
                    previous=str(command.previous_id) if command.previous_id else None, retract=command.retract),
                    ensure_ascii=False)))
            # An intake record is always a proposal. Only this authenticated operator
            # action can issue a separate, scoped decision referencing its exact digest.
            approval = uuid4()
            evidence = Evidence(id=uuid4(), project_id=project, snapshot_id=scope.id, kind="decision",
                                source_id=approval, content_hash=original.evidence.content_hash)
            repos.evidence.add(evidence)
            _record(repos, evidence, "intent.decision", topic, text, key=key,
                    status="retracted" if command.retract else "verified", shared=shared, previous=previous,
                    approval=dict(decision_id=str(approval), original_evidence_id=str(original.evidence.id),
                                  content_hash=evidence.content_hash, snapshot_id=str(scope.id)))
            self.scope(repos, command)
            return effective(repos, scope)
