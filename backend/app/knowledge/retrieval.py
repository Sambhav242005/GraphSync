"""Branch-bound retrieval, human-readable projections and compact agent records.

Every projection in this module is derived from one exact ref/commit/overlay scope.
An explicit comparison reads a second scope and labels it as a proposal; facts from
one branch are never merged into the integration view. The human answer and the
agent records share the same evidence references.
"""

from collections.abc import Callable, Iterable, Sequence
from datetime import datetime, timezone
from enum import StrEnum
from typing import Literal
from uuid import UUID, uuid5

from pydantic import Field, model_validator

from app.contracts.domain import BranchRef, CommitSha, ContentHash, Contract, Nonnegative, Positive
from app.projects.service import ProjectError

from .ask_types import AskRequest, KnowledgeAnswer
from .facts import FactScope, FactsService, FactsView, GraphFact, UnitKind, UnitState
from .graph_types import IndexGraphRequest


MAX_RECORDS = 16
MAX_EVIDENCE = 12
MAX_HISTORY = 60


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _terms(text: str) -> set[str]:
    return {word for word in text.casefold().replace("_", " ").split() if len(word) > 2}


def _score(question: str, *parts: object) -> int:
    wanted = _terms(question)
    if not wanted:
        return 0
    haystack = _terms(" ".join(str(part) for part in parts if part))
    return len(wanted & haystack)


class ArchitectureLevel(StrEnum):
    SYSTEM = "system"
    FEATURE = "feature"
    CODE = "code"


class EvidenceRef(Contract):
    id: str
    label: str
    path: str | None = None
    lines: str | None = None
    source_hash: str | None = None
    status: str = "observed"
    predicate: str | None = None


class ArchitectureUnit(Contract):
    id: str
    level: ArchitectureLevel
    title: str
    summary: str
    flow: tuple[str, ...] = ()
    status: str = "observed"
    stale: bool = False
    disputed: bool = False
    ref: str
    commit_sha: str
    evidence: tuple[EvidenceRef, ...] = ()
    dependencies: tuple[str, ...] = ()


class ArchitectureView(Contract):
    ref: BranchRef
    commit_sha: CommitSha
    overlay_hash: ContentHash | None = None
    generation: Nonnegative = 0
    state: Literal["pending", "ready", "stale", "partial", "unavailable"] = "ready"
    system: ArchitectureUnit | None = None
    features: tuple[ArchitectureUnit, ...] = ()
    code: tuple[ArchitectureUnit, ...] = ()
    unresolved: tuple[str, ...] = ()
    coverage: str = "No units were published for this revision."
    generated_at: str = ""


class ArchitectureHistoryEntry(Contract):
    commit: CommitSha
    overlay: ContentHash | None = None
    unit_id: str
    title: str
    status: str
    version: Positive
    level: ArchitectureLevel | None = None


class ArchitectureHistory(Contract):
    ref: BranchRef
    entries: tuple[ArchitectureHistoryEntry, ...] = ()
    truncated: bool = False


class BranchComparison(Contract):
    source_ref: BranchRef
    source_commit: CommitSha
    target_ref: BranchRef
    target_commit: CommitSha
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    proposal_only: tuple[str, ...] = ()
    compared: bool = True
    note: str = "The target scope is shown separately; it is not evidence on the source branch."


class CompactRecord(Contract):
    id: str
    source: Literal["facts", "units", "graph", "ask", "comparison"]
    level: Literal["system", "feature", "code", "structure"]
    title: str
    text: str
    status: str
    ref: str
    commit_sha: str
    evidence: tuple[EvidenceRef, ...] = ()
    score: Nonnegative = 0


class RetrievalRequest(Contract):
    question: str = Field(min_length=1, max_length=512)
    ref: BranchRef
    commit_sha: CommitSha
    snapshot_id: UUID | None = None
    overlay_hash: ContentHash | None = None
    overlay_generation: Positive | None = None
    history_commit: CommitSha | None = None
    compare_ref: BranchRef | None = None
    compare_commit: CommitSha | None = None
    limit: Positive = 8

    @model_validator(mode="after")
    def validate_scope(self) -> "RetrievalRequest":
        if (self.overlay_hash is None) != (self.overlay_generation is None):
            raise ValueError("An overlay requires both its hash and generation")
        if (self.compare_ref is None) != (self.compare_commit is None):
            raise ValueError("A branch comparison requires both a ref and a commit")
        return self

    def scope(self, project_id: UUID) -> FactScope:
        return FactScope(
            ref=self.ref, commit_sha=self.commit_sha, overlay_hash=self.overlay_hash,
            overlay_generation=self.overlay_generation, snapshot_id=self.snapshot_id,
        )


class RetrievalResult(Contract):
    ref: BranchRef
    commit_sha: CommitSha
    overlay_hash: ContentHash | None = None
    generation: Nonnegative = 0
    answer: str
    unresolved: bool
    abstention_reason: str | None = None
    answer_source: Literal["ask", "local"] = "local"
    records: tuple[CompactRecord, ...] = ()
    sources: tuple[str, ...] = ()
    coverage: str = ""
    comparison: BranchComparison | None = None


Answerer = Callable[[UUID, AskRequest], KnowledgeAnswer | None]


def _span(value: GraphFact, evidence_id: str) -> EvidenceRef:
    span = value.span
    lines = None
    if span is not None:
        lines = f"Line {span.start_line}" if span.start_line == span.end_line else \
            f"Lines {span.start_line}–{span.end_line}"
    return EvidenceRef(
        id=evidence_id, label=evidence_id[:12], path=span.path if span else None, lines=lines,
        source_hash=value.source_hash, status=value.status.value, predicate=value.predicate,
    )


def _evidence_for_ids(view: FactsView, ids: Iterable[UUID]) -> tuple[EvidenceRef, ...]:
    by_id = {fact.id: fact for fact in view.facts}
    refs = []
    for evidence_id in ids:
        fact = by_id.get(evidence_id)
        if fact is not None:
            refs.append(_span(fact, str(evidence_id)))
        else:
            refs.append(EvidenceRef(id=str(evidence_id), label=str(evidence_id)[:12],
                                    status=UnitState.INFERRED.value))
    return tuple(refs[:MAX_EVIDENCE])


def build_living_architecture(
    facts: FactsService, project_id: UUID, scope: FactScope, *, unresolved: Sequence[str] = (),
) -> ArchitectureView:
    """Project effective facts and units into a short System/Feature/Code story."""
    view = facts.view(project_id, scope)
    units_by_kind: dict[UnitKind, list] = {kind: [] for kind in UnitKind}
    for unit in view.units:
        units_by_kind[unit.kind].append(unit)
    stale = any(unit.status == UnitState.STALE for unit in view.units)

    def project(unit, level: ArchitectureLevel) -> ArchitectureUnit:
        status = unit.status.value
        return ArchitectureUnit(
            id=str(unit.id), level=level, title=unit.title, summary=unit.summary,
            flow=tuple(unit.flow[:8]), status=status,
            stale=status == UnitState.STALE.value, disputed=status == UnitState.DISPUTED.value,
            ref=unit.ref, commit_sha=unit.commit_sha,
            evidence=_evidence_for_ids(view, unit.evidence_ids),
            dependencies=tuple(unit.dependency_ids[:12]),
        )

    system_units = [project(unit, ArchitectureLevel.SYSTEM) for unit in units_by_kind[UnitKind.SYSTEM]]
    features = tuple(project(unit, ArchitectureLevel.FEATURE) for unit in units_by_kind[UnitKind.FEATURE])
    code = tuple(project(unit, ArchitectureLevel.CODE) for unit in units_by_kind[UnitKind.CODE])
    coverage = (
        f"{len(features)} features and {len(code)} code units grounded in "
        f"{len(view.facts)} facts at this revision."
    )
    if not view.facts and not view.units:
        coverage = "No units were published for this revision. Nothing is inferred from other branches."
    return ArchitectureView(
        ref=scope.ref, commit_sha=scope.commit_sha, overlay_hash=scope.overlay_hash,
        generation=scope.overlay_generation or 0,
        state="stale" if stale else view.state,
        system=system_units[0] if system_units else None,
        features=features, code=code,
        unresolved=tuple(dict.fromkeys(unresolved))[:MAX_EVIDENCE],
        coverage=coverage, generated_at=_now(),
    )


def architecture_history(
    facts: FactsService, project_id: UUID, ref: BranchRef, unit_ids: Sequence[str], *,
    limit: int = MAX_HISTORY,
) -> ArchitectureHistory:
    """Read the revision timeline of the units currently in view."""
    entries: list[ArchitectureHistoryEntry] = []
    seen: set[tuple[str, str, int]] = set()
    for unit_id in unit_ids[:MAX_EVIDENCE]:
        try:
            history = facts.history(project_id, ref, unit_id)
        except ProjectError:
            continue
        for entry in history.entries[:limit]:
            unit = entry.unit
            if unit is None:
                continue
            key = (unit_id, entry.commit, unit.version)
            if key in seen:
                continue
            seen.add(key)
            level = {"system": ArchitectureLevel.SYSTEM, "feature": ArchitectureLevel.FEATURE,
                     "code": ArchitectureLevel.CODE}.get(unit.kind.value)
            entries.append(ArchitectureHistoryEntry(
                commit=entry.commit, overlay=entry.overlay, unit_id=unit_id,
                title=unit.title, status=unit.status.value, version=unit.version, level=level,
            ))
    entries.sort(key=lambda item: (item.commit, item.unit_id, item.version), reverse=True)
    return ArchitectureHistory(ref=ref, entries=tuple(entries[:limit]), truncated=len(entries) > limit)


def compare_branches(
    facts: FactsService, project_id: UUID, source: FactScope, target: FactScope,
) -> BranchComparison:
    """Compare two exact scopes without unioning their facts."""
    left = facts.view(project_id, source)
    right = facts.view(project_id, target)
    before = {unit.id: unit for unit in left.units}
    after = {unit.id: unit for unit in right.units}
    changed = tuple(sorted(
        str(unit_id) for unit_id in before.keys() & after.keys()
        if (before[unit_id].summary, before[unit_id].status, before[unit_id].version)
        != (after[unit_id].summary, after[unit_id].status, after[unit_id].version)
    ))
    added = tuple(sorted(str(unit_id) for unit_id in after.keys() - before.keys()))
    removed = tuple(sorted(str(unit_id) for unit_id in before.keys() - after.keys()))
    return BranchComparison(
        source_ref=source.ref, source_commit=source.commit_sha,
        target_ref=target.ref, target_commit=target.commit_sha,
        added=added, changed=changed, removed=removed, proposal_only=added,
    )


class RetrievalRouter:
    """Facts + structural graph + Ask Knowledge, projected once for agents and humans."""

    def __init__(
        self, facts: FactsService, graph: object | None = None,
        answerer: Answerer | None = None, *, max_records: int = MAX_RECORDS,
    ) -> None:
        self._facts = facts
        self._graph = graph
        self._answerer = answerer
        self._max_records = max(1, min(max_records, MAX_RECORDS))

    @staticmethod
    def _check(request: RetrievalRequest, project_id: UUID) -> FactScope:
        scope = request.scope(project_id)
        identity = scope.identity(project_id)
        if request.snapshot_id is not None and request.snapshot_id != identity:
            raise ProjectError("snapshot_changed", "The requested graph snapshot changed", status=409)
        return scope

    def _graph_records(self, project_id: UUID, scope: FactScope, question: str) -> list[CompactRecord]:
        if self._graph is None:
            return []
        try:
            view = self._graph.get(project_id, IndexGraphRequest(
                snapshot_id=scope.identity(project_id), ref=scope.ref,
                commit_sha=scope.commit_sha,
            ))
        except (ProjectError, AttributeError, TypeError, ValueError, OSError):
            return []
        nodes = getattr(view, "nodes", ())
        records: list[CompactRecord] = []
        for node in nodes[: self._max_records]:
            evidence = getattr(node, "evidence", None)
            span = getattr(evidence, "span", None) if evidence is not None else None
            ref = EvidenceRef(
                id=str(getattr(evidence, "id", node.id)), label=getattr(node, "kind", "structure"),
                path=getattr(span, "path", None),
                lines=(f"Line {span.start_line}" if span is not None and
                       span.start_line == span.end_line else
                       f"Lines {span.start_line}–{span.end_line}" if span is not None else None),
                source_hash=getattr(evidence, "content_hash", None),
                status=getattr(node, "kind", "structure"),
            )
            records.append(CompactRecord(
                id=str(node.id), source="graph", level="structure",
                title=getattr(node, "name", "Code structure"),
                text=f"Observed {getattr(node, 'kind', 'node')} at {getattr(node, 'path', '')}.",
                status=getattr(node, "kind", "observed"), ref=scope.ref,
                commit_sha=scope.commit_sha, evidence=(ref,),
                score=_score(question, getattr(node, "name", ""), getattr(node, "path", "")),
            ))
        return records

    def _fact_records(self, view: FactsView, question: str) -> list[CompactRecord]:
        records: list[CompactRecord] = []
        for fact in view.facts[: self._max_records]:
            value = fact.value if isinstance(fact.value, dict) else {"value": fact.value}
            text = " ".join(str(part) for part in value.values() if isinstance(part, str))
            records.append(CompactRecord(
                id=str(fact.id), source="facts", level="code",
                title=str(value.get("name", fact.subject_id)),
                text=text[:400] or f"{fact.predicate} at this revision.",
                status=fact.status.value, ref=fact.ref, commit_sha=fact.commit_sha,
                evidence=(_span(fact, str(fact.id)),),
                score=_score(question, fact.subject_id, fact.predicate, text),
            ))
        return records

    def _unit_records(self, view: FactsView, question: str) -> list[CompactRecord]:
        records: list[CompactRecord] = []
        level = {UnitKind.SYSTEM: "system", UnitKind.FEATURE: "feature", UnitKind.CODE: "code"}
        for unit in view.units[: self._max_records]:
            records.append(CompactRecord(
                id=str(unit.id), source="units", level=level.get(unit.kind, "code"),
                title=unit.title, text=unit.summary, status=unit.status.value,
                ref=unit.ref, commit_sha=unit.commit_sha,
                evidence=_evidence_for_ids(view, unit.evidence_ids),
                score=_score(question, unit.title, unit.summary, " ".join(unit.flow)),
            ))
        return records

    def _answer(
        self, project_id: UUID, request: RetrievalRequest, scope: FactScope,
    ) -> tuple[str, bool, str | None, str, tuple[EvidenceRef, ...]]:
        if self._answerer is None:
            return ("No answer model was available at this revision. The matching evidence is listed below.",
                    True, "The answer provider was unavailable; no answer was generated.", "local", ())
        ask = AskRequest(
            snapshot_id=scope.identity(project_id), ref=scope.ref, commit_sha=scope.commit_sha,
            question=request.question, overlay_hash=request.overlay_hash,
            overlay_generation=request.overlay_generation, history_commit=request.history_commit,
        )
        try:
            answer = self._answerer(project_id, ask)
        except (ProjectError, RuntimeError, ValueError, OSError):
            answer = None
        if answer is None:
            return ("The available evidence did not establish an answer. Inspect the sources below.",
                    True, "The answer model abstained or was unavailable.", "local", ())
        evidence = tuple(
            EvidenceRef(id=item.id, label=item.title[:80], path=item.path,
                        lines=f"Line {item.line}" if item.line else None, status=item.source)
            for item in answer.evidence[:MAX_EVIDENCE]
        )
        if answer.unresolved:
            return (answer.answer, True, "The answer was marked unresolved by the model.", "ask", evidence)
        return answer.answer, False, None, "ask", evidence

    def run(self, project_id: UUID, request: RetrievalRequest) -> RetrievalResult:
        scope = self._check(request, project_id)
        view = self._facts.view(project_id, scope)
        answer, unresolved, reason, answer_source, answer_evidence = self._answer(
            project_id, request, scope,
        )
        records = self._fact_records(view, request.question)
        records.extend(self._unit_records(view, request.question))
        records.extend(self._graph_records(project_id, scope, request.question))
        answer_ids = {item.id for item in answer_evidence}
        for offset, item in enumerate(answer_evidence, 1):
            records.append(CompactRecord(
                id=f"ask:{offset}:{item.id}", source="ask", level="feature",
                title=item.label, text=item.label, status=item.status,
                ref=scope.ref, commit_sha=scope.commit_sha, evidence=(item,),
                score=_score(request.question, item.label) + 1,
            ))
        seen: dict[str, CompactRecord] = {}
        for record in records:
            seen.setdefault(record.id, record)
        ordered = sorted(seen.values(), key=lambda item: (-item.score, item.id))
        if not ordered and not answer_ids:
            unresolved = True
            reason = reason or "No evidence was published for this exact revision."
        records = ordered[: self._max_records]
        sources = tuple(dict.fromkeys(
            ref.id for record in records for ref in record.evidence
        ))[:MAX_EVIDENCE]
        comparison = None
        if request.compare_ref is not None and request.compare_commit is not None:
            target = FactScope(
                ref=request.compare_ref, commit_sha=request.compare_commit,
                overlay_hash=request.overlay_hash, overlay_generation=request.overlay_generation,
            )
            comparison = compare_branches(self._facts, project_id, scope, target)
        coverage = (
            f"{len(records)} compact records from facts, structure and Ask Knowledge at "
            f"{scope.ref[:24]} @ {scope.commit_sha[:12]}. No cross-branch union."
        )
        return RetrievalResult(
            ref=scope.ref, commit_sha=scope.commit_sha, overlay_hash=scope.overlay_hash,
            generation=scope.overlay_generation or 0, answer=answer, unresolved=unresolved,
            abstention_reason=reason, answer_source=answer_source,
            records=tuple(records), sources=sources, coverage=coverage, comparison=comparison,
        )


def architecture_unit_id(project_id: UUID, scope: FactScope, title: str) -> str:
    """Stable projection id for an externally supplied architecture note."""
    return str(uuid5(project_id, f"architecture:{scope.ref}:{scope.commit_sha}:{title}"))
