"""Build a bounded structural graph from typed, revision-bound index observations."""

from collections import Counter, defaultdict
import json
from uuid import UUID, uuid5

from app.cognition.redaction import redact_excerpt
from app.contracts.domain import Evidence, Snapshot, SourceSpan
from app.ingestion.incremental import local_import_candidates
from app.ingestion.models import IndexedFile, StructuralIndex, StructuralRecord

from .graph_types import EdgeKind, GraphEdge, GraphNode, GraphView, NodeKind, Resolution, SourceColumns

MAX_NODES = 800
MAX_EDGES = 2_000
MAX_LABEL = 300


def _label(name: str) -> str:
    return redact_excerpt(name)[0][:MAX_LABEL]


def _key(*parts: object) -> str:
    return json.dumps(parts, ensure_ascii=True, separators=(",", ":"))


def _evidence(scope: Snapshot, file: IndexedFile, span: SourceSpan, columns: SourceColumns | None) -> Evidence:
    evidence_id = uuid5(scope.id, _key(
        file.content_hash, span.model_dump(mode="json"), columns.model_dump(mode="json") if columns else None,
    ))
    return Evidence(
        id=evidence_id, project_id=scope.project_id, snapshot_id=scope.id,
        kind="source", content_hash=file.content_hash, span=span,
    )


class _Projection:
    def __init__(self, index: StructuralIndex) -> None:
        self.scope = index.snapshot
        self.nodes: list[GraphNode] = []
        self.edges: list[GraphEdge] = []
        self.partial = bool(index.omitted_paths or index.invalid_paths)

    def node(self, file: IndexedFile, kind: NodeKind, name: str, occurrence: int | None,
             span: SourceSpan, columns: SourceColumns | None) -> GraphNode:
        display_name = _label(name)
        node = GraphNode(
            id=uuid5(self.scope.project_id, _key(kind, file.path, display_name, occurrence)),
            kind=kind, name=display_name, path=file.path, evidence=_evidence(self.scope, file, span, columns),
            columns=columns,
        )
        self.nodes.append(node)
        return node

    def edge(self, source: UUID, target: UUID | None, kind: EdgeKind, name: str, resolution: Resolution,
             evidence: Evidence, columns: SourceColumns | None) -> None:
        if len(self.edges) >= MAX_EDGES:
            self.partial = True
            return
        self.edges.append(GraphEdge(
            source_id=source, target_id=target, kind=kind, name=_label(name),
            resolution=resolution, evidence=evidence, columns=columns,
        ))

    def file(self, file: IndexedFile) -> None:
        if file.content_hash is None or len(self.nodes) >= MAX_NODES or redact_excerpt(file.path)[1]:
            self.partial = True
            return
        self.partial = self.partial or file.state != "indexed"
        file_node = self.node(file, "file", file.path, None, SourceSpan(path=file.path, start_line=1, end_line=1), None)
        counts: Counter[tuple[str, str]] = Counter()
        name_counts = Counter(record.name for record in file.records if record.kind == "definition")
        definitions: dict[str, list[UUID]] = defaultdict(list)
        file_nodes: dict[int, GraphNode] = {}
        for number, record in enumerate(file.records):
            if record.kind not in {"definition", "route", "test"}:
                continue
            if len(self.nodes) >= MAX_NODES:
                self.partial = True
                break
            key = (record.kind, _label(record.name))
            counts[key] += 1
            columns, span = _location(record)
            node = self.node(file, record.kind, record.name, counts[key], span, columns)
            file_nodes[number] = node
            if record.kind == "definition":
                definitions[record.name].append(node.id)

        for number, record in enumerate(file.records):
            if len(self.edges) >= MAX_EDGES:
                self.partial = True
                break
            sources = definitions.get(record.container or "")
            owner = sources[0] if sources and name_counts[record.container] == 1 else file_node.id
            node = file_nodes.get(number)
            if record.kind in {"definition", "route", "test"} and node is None:
                continue
            if node:
                assert node.evidence is not None
                self.edge(owner, node.id, "contains", record.name, "observed", node.evidence, node.columns)
                if record.kind == "definition" or record.target is None:
                    continue
                owner = node.id
            columns, span = _location(record)
            candidate = record.target or (record.name if record.kind == "export" else None)
            candidates = definitions.get(candidate or "") if record.kind != "import" else None
            target = candidates[0] if candidates and name_counts[candidate] == 1 else None
            resolution: Resolution = "heuristic" if target else "unresolved"
            label = record.target or record.name if record.kind == "import" else record.name
            self.edge(owner, target, record.kind, label, resolution, _evidence(self.scope, file, span, columns), columns)


def _location(record: StructuralRecord) -> tuple[SourceColumns, SourceSpan]:
    columns = SourceColumns(start_utf8=record.start_column_utf8, end_utf8=record.end_column_utf8)
    span = record.span.model_copy(update={"symbol": _label(record.name)})
    return columns, span


def project_index(index: StructuralIndex) -> GraphView:
    projection = _Projection(index)
    for file in index.files:
        projection.file(file)
    indexed_files = {file.path: file for file in index.files if file.language is not None}
    file_nodes = {node.path: node.id for node in projection.nodes if node.kind == "file" and node.path in indexed_files}
    for number, edge in enumerate(projection.edges):
        if edge.kind != "import" or edge.evidence.span is None:
            continue
        path = edge.evidence.span.path
        source = indexed_files.get(path)
        if source is None:
            continue
        matches = (local_import_candidates(source, edge.name) & file_nodes.keys()) - {path}
        if len(matches) == 1:
            projection.edges[number] = edge.model_copy(update={"target_id": file_nodes[matches.pop()], "resolution": "heuristic"})
    return GraphView(
        scope=index.snapshot, nodes=tuple(projection.nodes), edges=tuple(projection.edges), truncated=projection.partial,
    )
