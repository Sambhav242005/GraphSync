"""Bind compact, authorized graph context to each actual Codex turn."""

from hashlib import sha256
import json
from uuid import uuid4

from app.db.contexts import Receipt, now
from app.knowledge.architecture import ArchitectureService
from app.knowledge.decisions import effective
from app.projects.service import ProjectError

from .context import safe_text
from .local import Blocked


def _hash(data):
    return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


class IntentConflict(Blocked):
    """An operator decision is required before this worker can continue."""


def intent(repos, scope, task):
    decisions = [f for f in effective(repos, scope).facts
                 if f.layer == "intentional" and f.task_id in (None, task.id)]
    if any(f.status == "disputed" for f in decisions):
        raise IntentConflict("Conflicting decisions on this branch. Resolve them in Knowledge before retrying.")
    approved = [f for f in decisions if f.status == "verified"]
    return _hash(sorted(str(f.id) for f in approved)), approved


def review_current(repos, scope, task, expected):
    if expected is not None and intent(repos, scope, task)[0] != expected:
        raise Blocked("The approved requirements changed. Run a new attempt with current decisions.")


class Changed(Blocked):
    """Context became stale before submission. The same thread can take a fresh turn."""


class Manifest:
    def __init__(self, db, scope, task, attempt, grant):
        self.db, self.task, self.attempt, self.grant = db, task, attempt, grant
        try:
            graph, self.units = ArchitectureService(db)._materialize(task.project_id, scope)
            self.scope = graph.scope
        except ProjectError as error:
            if error.code != "graph_index_unavailable":
                raise Blocked("Branch changed while preparing worker context.") from None
            # Exact repository reads still work when the optional graph exceeds its budget.
            with db.read(task.project_id) as repos:
                self.scope = repos.snapshots.get(attempt.snapshot_id)
            self.units = {}
        if self.scope.id != attempt.snapshot_id or self.scope.project_id != task.project_id:
            raise Blocked("Graph evidence belongs to another worker input.")

    def prepare(self, turn, paths, skills, saved=None):
        scope, task = self.scope, self.task
        with self.db.transaction(task.project_id) as repos:
            current = repos.attempts.get(self.attempt.id)
            if current.state != "running" or repos.tasks.get(task.id) != task:
                raise Blocked("Task changed before submitting worker context.")
            previous = repos.contexts.last_accepted(current.id)
            version, decisions = intent(repos, scope, task)
            entries, sources = {}, []
            for fact in decisions:
                key = str(fact.id)
                entry = dict(id=key, kind=fact.predicate, evidence=str(fact.evidence_id))
                if fact.predicate != "intent.requirement":  # Criteria are already sent in full.
                    entry.update(topic=fact.topic, text=fact.text)
                entries[key] = entry
                sources.append(fact.evidence_id)
            selected = []
            for path in paths:
                unit = self.units.get(path)
                if not unit or not safe_text(unit.summary):
                    continue
                selected.append(path)
                citation = unit.symbols[0].evidence_id if unit.symbols else unit.evidence_ids[0]
                entries[unit.digest] = dict(id=unit.digest, kind="semantic", path=path, evidence=str(citation),
                                            summary=unit.summary[:360], inferred=True)
                sources.append(citation)
                if len(selected) >= 5:
                    break
            revision = _hash([str(scope.id), scope.graph_revision, str(self.grant.id), sorted(entries), skills])
            prior = set(previous.items) if previous else set()
            # A new grant starts its own receipt chain. Diff only against the
            # returned context of this exact, authenticated predecessor turn.
            if not previous and saved and saved.get("followup"):
                earlier = repos.contexts.last_accepted(saved["followup"])
                if (earlier and earlier.status == "returned" and earlier.task_id == task.id
                        and earlier.snapshot_id == scope.id and earlier.provider_turn == _hash(saved["turn_id"])):
                    prior = set(earlier.items)
            # An interrupted first submission can resume before any response. Always
            # provide the complete current context again when resending a pending turn.
            full = bool(saved and saved.get("pending"))
            changes = [v for k, v in entries.items() if k not in prior or full]
            removed = sorted(prior - entries.keys())
            body = dict(snapshot=str(scope.id), graph_revision=scope.graph_revision, revision=revision,
                        base=previous.revision if previous else None, changed=changes, removed=removed)
            if len(json.dumps(body, ensure_ascii=False).encode()) > 12000:
                raise Blocked("Approved context exceeds the turn limit. Shorten project decisions in Knowledge.")
            self.item = Receipt(
                id=uuid4(), task_id=task.id, attempt_id=current.id, snapshot_id=scope.id, grant_id=self.grant.id,
                previous_id=previous.id if previous else None, revision=revision, intent_revision=version,
                graph_revision=scope.graph_revision, turn=turn + 1, items=tuple(entries), evidence=tuple(sources),
                paths=tuple(selected), changes=len(changes), removed=len(removed), created_at=now())
            if not full:
                self._stage(repos, current)
            return body

    def _stage(self, repos, current):
        repos.contexts.add(self.item)
        repos.attempts.update(current.model_copy(update={"context_manifest_id": self.item.id}))

    def checkpoint(self, repos, session, accepted):
        receipt = repos.contexts.get(self.item.id)
        if not receipt:
            # A recovered thread may return its already completed answer. Record
            # a new delivery only when the provider actually starts a new turn.
            if self.item.intent_revision != intent(repos, self.scope, self.task)[0]:
                raise Changed("Context changed during recovery.")
            self._stage(repos, repos.attempts.get(self.attempt.id))
            receipt = self.item
        if not accepted:
            if receipt.invalidated_at:
                raise Changed("Approved decisions changed before this turn.")
            return
        if not session.turn_id:
            raise Blocked("Codex did not identify the submitted turn.")
        model = session.model if session.model and safe_text(session.model) else None
        if repos.contexts.accept(receipt, _hash(session.turn_id), model):
            repos.events.append("context.delivered", dict(manifest_id=str(receipt.id),
                attempt_id=str(self.attempt.id), revision=receipt.revision, turn=receipt.turn),
                snapshot_id=self.scope.id, graph_revision=self.scope.graph_revision)

    def reply(self, session, saved):
        with self.db.transaction(self.task.project_id) as repos:
            if session.replayed:
                old = repos.contexts.get(saved.get("manifest")) if saved else None
                if not old or old.attempt_id != self.attempt.id or old.grant_id != self.grant.id:
                    raise Blocked("The saved reply has no matching evidence manifest.")
                self.item = old
                current = repos.attempts.get(self.attempt.id)
                repos.attempts.update(current.model_copy(update={"context_manifest_id": old.id}))
            receipt = repos.contexts.get(self.item.id)
            if receipt.accepted_at and repos.contexts.returned(receipt, _hash(session.turn_id), session.total_tokens):
                repos.events.append("context.ack", dict(
                    manifest_id=str(receipt.id), attempt_id=str(self.attempt.id), basis="structured_reply",
                    revision=receipt.revision, turn=receipt.turn), snapshot_id=self.scope.id,
                    graph_revision=self.scope.graph_revision)
            return receipt.intent_revision == intent(repos, self.scope, self.task)[0]

    def current(self):
        with self.db.read(self.task.project_id) as repos:
            return self.item.intent_revision == intent(repos, self.scope, self.task)[0]
