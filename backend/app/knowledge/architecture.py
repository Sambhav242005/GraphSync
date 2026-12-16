"""Deterministic, revision-bound explanations derived from the published graph."""

from collections import defaultdict
from hashlib import sha256
import json
from pathlib import PurePosixPath
from typing import Literal
from uuid import UUID, uuid5

from app.contracts.domain import ContentHash, Contract, GraphRecord, RepoPath, Snapshot
from app.contracts.ports import SemanticUnit
from app.ingestion.indexer import StructuralIndexer, _parser_version
from app.projects.service import ProjectError, ProjectService

from .decisions import clean, effective
from .graph import GraphService, LIMITS, _read
from .graph_types import GraphView, IndexGraphRequest

ENGINE = "static-flow-v2"


class ArchitectureRequest(IndexGraphRequest):
    as_of: UUID | None = None
    compare: IndexGraphRequest | None = None


class Symbol(Contract):
    node_id: UUID
    name: str
    kind: str
    line: int
    evidence_id: UUID
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    failures: tuple[str, ...]
    steps: tuple[str, ...]


class Unit(SemanticUnit):
    path: RepoPath
    digest: ContentHash
    status: Literal["inferred"] = "inferred"
    symbols: tuple[Symbol, ...]
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    dependencies: tuple[RepoPath, ...]
    unresolved: tuple[str, ...]
    reused_from: UUID | None = None


class System(Contract):
    directory: str
    paths: tuple[RepoPath, ...]
    entry_points: tuple[str, ...]
    dependencies: tuple[RepoPath, ...]


class Change(Contract):
    topic: str
    here: tuple[str, ...]
    there: tuple[str, ...]


class Comparison(Contract):
    contracts: tuple[Change, ...]
    intent: tuple[Change, ...]
    scope: Snapshot
    only_here: tuple[RepoPath, ...]
    only_there: tuple[RepoPath, ...]
    changed: tuple[RepoPath, ...]
    affected: tuple[RepoPath, ...]
    unchanged: int


class Architecture(Contract):
    scope: Snapshot
    systems: tuple[System, ...]
    units: tuple[Unit, ...]
    history: tuple[Snapshot, ...]
    comparison: Comparison | None = None


def _unique(items, cap=32):
    return tuple(dict.fromkeys(items))[:cap]


def _labels(items):
    return tuple(clean(label)[:180] for label in items)


def _digest(data):
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _load(repos, scope):
    return {r.value["path"]: Unit.model_validate({**r.value, "snapshot_id": scope.id,
                                                  "evidence_ids": r.evidence_ids})
            for r in repos.graph.layer(scope.id, "semantic") if r.predicate == ENGINE}


def _summarize(scope, path, digest, evidence, nodes, edges, observations, dependencies):
    details = {(r.span.start_line, r.start_column_utf8, clean(r.name)[:300]): r
               for r in observations if r.kind == "definition"}
    links = defaultdict(list)
    unresolved = []
    for e in edges:
        if e.kind == "contains":
            continue
        if not e.target_id:
            unresolved.append(e.name)
        verb = {"import": "imports", "render": "renders", "route": "routes to",
                "test": "checks", "export": "exports", "call": "calls"}[e.kind]
        links[e.source_id].append(f"{verb} {e.name}" + (" (unresolved)" if not e.target_id else ""))
    symbols = []
    for node in nodes:
        if node.kind == "file":
            continue
        span = node.evidence.span
        record = details.get((span.start_line, node.columns.start_utf8, node.name)) if node.columns else None
        symbols.append(Symbol(
            name=node.name, node_id=node.id, kind=node.kind, line=span.start_line, evidence_id=node.evidence.id,
            inputs=_labels(record.inputs) if record else (), outputs=_labels(record.outputs) if record else (),
            failures=_labels(record.failures) if record else (), steps=_unique(links[node.id], 16)))
    exported = [e.name for e in edges if e.kind == "export"]
    entry = [s.name for s in symbols if s.kind == "route"] or exported or [
        s.name for s in symbols if s.kind == "definition" and not s.name.startswith("_")]
    steps = [f"{s.name} {step}" for s in symbols for step in s.steps]
    steps.extend(f"{PurePosixPath(path).name} {step}" for step in links[nodes[0].id])
    summary = (f"{PurePosixPath(path).name} defines " + ", ".join(_unique(entry, 5)) + "."
               if entry else f"{PurePosixPath(path).name} has no identified entry point.")
    if steps:
        summary += " " + ". ".join(steps[:3]) + "."
    if dependencies:
        summary += " Local imports include " + ", ".join(dependencies[:4]) + "."
    return Unit(snapshot_id=scope.id, feature=entry[0] if entry else PurePosixPath(path).stem, path=path,
                digest=digest, model_version=ENGINE, summary=summary, steps=_unique(steps),
                evidence_ids=evidence, symbols=symbols, dependencies=dependencies, unresolved=_unique(unresolved),
                inputs=_unique(v for s in symbols for v in s.inputs),
                outputs=_unique(f"{s.name} {v}" for s in symbols for v in s.outputs),
                failure_paths=_unique(f"{s.name} {v}" for s in symbols for v in s.failures))


def _inputs(graph: GraphView, indexed):
    files = {f.path: f for f in indexed.files}
    roots = {n.path: n for n in graph.nodes if n.kind == "file"}
    targets = {n.id: n.path for n in graph.nodes}
    symbols, edges, direct = defaultdict(list), defaultdict(list), defaultdict(set)
    for node in graph.nodes:
        if node.kind != "file":
            symbols[node.path].append(node)
    for edge in graph.edges:
        owner = targets[edge.source_id]
        edges[owner].append(edge)
        if edge.kind == "import" and edge.target_id in targets:
            direct[owner].add(targets[edge.target_id])
    # Use stable entity identities plus scoped content hashes. A transitive set
    # handles cycles without recursive hashing or borrowing another branch's units.
    hashes = {p: root.evidence.content_hash for p, root in roots.items()}
    keys = {p: _digest([hashes[p], files[p].parser_version if p in files else None,
                       [str(n.id) for n in symbols[p]],
                       [(e.kind, e.name, str(e.source_id), str(e.target_id)) for e in edges[p]]]) for p in roots}
    for path, node in sorted(roots.items()):
        seen, pending = {path}, [path]
        while pending:
            for target in direct[pending.pop()] - seen:
                seen.add(target)
                pending.append(target)
        digest = _digest([ENGINE, path, sorted((p, keys[p]) for p in seen)])
        nodes = [node, *symbols[path]]
        deps = tuple(sorted(direct[path]))
        evidence = tuple(dict.fromkeys([n.evidence.id for n in nodes] + [e.evidence.id for e in edges[path]] +
                                       [roots[p].evidence.id for p in deps]))
        yield (node, digest, evidence, nodes, edges[path], files.get(path), deps, {p: hashes[p] for p in seen})


def invalidate(repos, scope, graph, indexed):
    history = repos.snapshots.indexed_history(scope.ref)
    if not history:
        return
    previous = _load(repos, history[0])
    if not previous:
        return
    current = {node.path: digest for node, digest, *_ in _inputs(graph, indexed)}
    changed = sorted(path for path, unit in previous.items() if current.get(path) != unit.digest)
    if changed:
        repos.events.append("semantic.invalidated", dict(
            previous=str(history[0].id), changed=len(changed), paths=changed[:30]), snapshot_id=scope.id)


def _assemble(graph: GraphView, indexed, previous):
    scope = graph.scope
    for node, digest, evidence, nodes, edges, file, deps, inputs in _inputs(graph, indexed):
        path = node.path
        old = previous.get(path)
        if old and old.digest == digest:
            by_id = {n.id: n.evidence.id for n in nodes}
            unit = old.model_copy(update=dict(
                snapshot_id=scope.id, evidence_ids=evidence, reused_from=old.snapshot_id,
                symbols=tuple(s.model_copy(update={"evidence_id": by_id[s.node_id]}) for s in old.symbols)))
        else:
            records = file.records if file and file.content_hash == inputs[path] else ()
            unit = _summarize(scope, path, digest, evidence, nodes, edges, records, deps)
        yield node, unit, inputs


def _systems(units):
    groups = defaultdict(list)
    for unit in units:
        groups[str(PurePosixPath(unit.path).parent)].append(unit)
    for directory, features in sorted(groups.items()):
        paths = tuple(u.path for u in features)
        yield System(directory=directory, paths=paths, entry_points=_unique(u.feature for u in features),
                     dependencies=sorted({p for u in features for p in u.dependencies if p not in paths}))


def _changes(left, right):
    for topic in sorted(left.keys() | right.keys()):
        here, there = sorted(left.get(topic, set())), sorted(right.get(topic, set()))
        if here != there:
            yield Change(topic=topic, here=here, there=there)


def _signatures(units):
    return {p: {s.name + ("(" + ", ".join(s.inputs) + ")" if s.inputs else "")
                for s in u.symbols if s.kind in ("definition", "route")} for p, u in units.items()}


def _intent(repos, scope):
    result = defaultdict(set)
    for f in effective(repos, scope).facts:
        if f.layer == "intentional" and f.visibility == "revision":
            result[f.topic].add(f.text)
    return result


def _compare(repos, here, there, units, other):
    hashes = {n.path: n.evidence.content_hash for n in here.nodes if n.kind == "file"}
    compared = {n.path: n.evidence.content_hash for n in there.nodes if n.kind == "file"}
    common = hashes.keys() & compared.keys()
    changed = {p for p in common if hashes[p] != compared[p]}
    affected = {p for p in common - changed if p in units and p in other and units[p].digest != other[p].digest}
    return Comparison(contracts=tuple(_changes(_signatures(units), _signatures(other))),
                      intent=tuple(_changes(_intent(repos, here.scope), _intent(repos, there.scope))),
                      scope=there.scope, only_here=sorted(hashes.keys() - compared.keys()),
                      only_there=sorted(compared.keys() - hashes.keys()), changed=sorted(changed),
                      affected=sorted(affected), unchanged=len(common - changed - affected))


class ArchitectureService:
    def __init__(self, database):
        self.db = database
        self.graph = GraphService(database, ProjectService(database))

    def _materialize(self, project, requested):
        graph = self.graph.index(project, requested)
        scope = graph.scope
        with self.db.read(project) as repos:
            units = _load(repos, scope)
            if units or not graph.nodes:
                return graph, units
            previous = {}
            for past in repos.snapshots.indexed_history(scope.ref):
                if past.id != scope.id:
                    previous = _load(repos, past)
                    if previous:
                        break
            indexed = repos.graph.cached_index(scope.ref)
            registration = repos.projects.get()
        if not indexed or indexed.snapshot_id != scope.id or any(
                f.parser_version and f.language and f.parser_version != _parser_version(f.language)
                for f in indexed.files):
            try:
                indexed = StructuralIndexer(registration, limits=LIMITS).index(scope, previous=indexed)
            except (OSError, ValueError):
                raise ProjectError("graph_index_unavailable", "Cannot read this committed source.") from None
        assembled = list(_assemble(graph, indexed, previous))
        with self.db.transaction(project) as repos:
            self.graph._scope(repos, requested)
            units = _load(repos, scope)
            if units:
                return graph, units
            for node, unit, inputs in assembled:
                units[unit.path] = unit
                record = GraphRecord(id=uuid5(scope.id, ENGINE + ":" + unit.path), project_id=project,
                                     snapshot_id=scope.id, layer="semantic", subject_id=node.id,
                                     predicate=ENGINE, status="proposed", evidence_ids=unit.evidence_ids,
                                     revision=scope.graph_revision,
                                     value=unit.model_dump(mode="json", exclude={"snapshot_id", "evidence_ids"}))
                repos.graph.add(record)
                repos.graph.index_dependencies(record, unit.path, inputs)
            self.graph._scope(repos, requested)
        return graph, units

    def view(self, project, request):
        here, units = self._materialize(project, request)
        with self.db.read(project) as repos:
            history = repos.snapshots.indexed_history(here.scope.ref)
            if request.as_of and request.as_of != here.scope.id:
                old = repos.snapshots.get(request.as_of)
                if (not old or old.ref != here.scope.ref or old.overlay_hash or not old.graph_revision
                        or old.state not in ("ready", "partial")):
                    raise ProjectError("unknown_revision", "Select a published revision on this branch.")
                here, units = _read(repos, old), _load(repos, old)
                if not units and here.nodes:
                    raise ProjectError("missing_history", "No saved architecture for this revision.")
        comparison = None
        if request.compare:
            there, other = self._materialize(project, request.compare)
        with self.db.read(project) as repos:
            self.graph._scope(repos, request)
            if request.compare:
                self.graph._scope(repos, request.compare)
                comparison = _compare(repos, here, there, units, other)
        ordered = tuple(units[p] for p in sorted(units))
        return Architecture(scope=here.scope, systems=tuple(_systems(ordered)), units=ordered,
                            history=history, comparison=comparison)
