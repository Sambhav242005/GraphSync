"""Read-only, locally ranked evidence for factual questions and static explanations."""

import re
from time import monotonic
from typing import Literal
from uuid import UUID

from app.contracts.domain import Contract
from app.knowledge.architecture import ArchitectureRequest, ArchitectureService
from app.knowledge.decisions import effective
from app.projects.service import ProjectService

from .local import Blocked
from .repository import _policy, eligible
from .routing import RoutingTrace

Layer = Literal["auto", "source", "semantic", "intentional", "operational"]
_INTENT = set("decide decided decision decisions requirement requirements policy policies agreed clarification constraint".split())
_CHECKS = set("check checks failed passed failures repairs verification verified".split())
_STOP = set(("how what when where which who why did do does is are was were we i it has can you could on us for about "
             "any with the and at have show tell me latest this current branch revision of in please from will my our "
             "these last work works explain using to list change changes").split())


class Finding(Contract):
    evidence_id: UUID
    label: str
    text: str
    status: str
    path: str | None = None
    line: int | None = None
    visibility: str = "revision"


def _tokens(value):
    return set(re.findall(r"\w+", value.casefold()))


def _score(terms, label, details):
    return 5 * len(terms & _tokens(label)) + len(terms & _tokens(details))


def _semantic(db, project, request, terms):
    architecture = ArchitectureService(db).view(project, ArchitectureRequest(
        snapshot_id=request.snapshot_id, ref=request.ref, commit_sha=request.commit_sha, as_of=request.as_of))
    results = []
    for unit in architecture.units:
        if not eligible(unit.path):
            continue
        for symbol in unit.symbols:
            text = ". ".join((*(f"Uses {v}" for v in symbol.inputs[:4]), *symbol.steps[:5],
                              *symbol.outputs[:4], *symbol.failures[:4])) or unit.summary
            score = _score(terms, symbol.name + " " + unit.path, text)
            if score:
                results.append((score, Finding(label=symbol.name, path=unit.path, status="inferred",
                    text=text[:750], line=symbol.line, evidence_id=symbol.evidence_id)))
    ranked = sorted(results, key=lambda item: -item[0])
    return [item for score, item in ranked[:4] if score == ranked[0][0]]


def _recorded(db, project, request, layer, words, terms):
    board = ProjectService(db).board(project, request.snapshot_id, request.ref, request.commit_sha)
    with db.read(project) as repos:
        facts = [f for f in effective(repos, board.scope).facts if f.layer == layer]
    failed = bool(words & {"failed", "failures"})
    if layer == "operational" and failed != ("passed" in words):
        facts = [f for f in facts if f.predicate == ("check.failed" if failed else "check.passed")]
    matches = [(f, _score(terms, f.topic, f.text)) for f in facts]
    ranked = [f for f, score in sorted(matches, key=lambda pair: -pair[1]) if score or not terms]
    # Never cite one side of an unresolved disagreement by itself.
    selected = []
    for fact in ranked:
        if fact in selected:
            continue
        group = [f for f in facts if f.status == "disputed" and f.topic.casefold() == fact.topic.casefold()]
        chosen = group if fact.status == "disputed" else [fact]
        if len(selected) + len(chosen) > 5:
            break
        selected.extend(chosen)
    return [Finding(label=f.topic, text=f.text[:650], evidence_id=f.evidence_id, status=f.status,
                    visibility=f.visibility) for f in selected]


def lookup(db, project, request, question):
    start = monotonic()
    words = _tokens(question)
    layer = request.layer
    if request.as_of and layer != "semantic":
        raise Blocked("Select static explanations to ask about an earlier revision.")
    if layer == "auto":
        layer = "intentional" if words & _INTENT else "operational" if words & _CHECKS else "source"
    if layer == "source":
        return None
    with db.read(project) as repos:
        version = _policy(repos, None)
    terms = words - _STOP - _INTENT - _CHECKS
    found = (_semantic(db, project, request, terms) if layer == "semantic"
             else _recorded(db, project, request, layer, words, terms))
    ProjectService(db).board(project, request.snapshot_id, request.ref, request.commit_sha)
    with db.read(project) as repos:
        if _policy(repos, None) != version:
            raise Blocked("Project policy changed before answering.")
    trace = RoutingTrace(phase="source", mode="local", reason="scoped_evidence", route=layer,
                         context_count=len(found), duration_ms=int((monotonic() - start) * 1000), model=None,
                         tools=(), skill_source="none", provider_tokens=None)
    if not found:
        return "I couldn’t find matching evidence at this revision.", (), trace
    if any(item.status == "disputed" for item in found):
        heading = "The recorded decisions disagree. Resolve the conflicting versions before relying on them."
    elif layer == "semantic":
        heading = "Static analysis suggests the following behavior. Runtime behavior may differ."
    elif layer == "intentional":
        heading = "These requirements were approved. Implementation needs separate verification."
    else:
        heading = "These observations apply to the checked candidates at this input revision."
    lines = [(f"{f.path} · " if f.path else "") + f"{f.label} — {f.text}" for f in found]
    return heading + "\n\n" + "\n".join(lines), tuple(found), trace
