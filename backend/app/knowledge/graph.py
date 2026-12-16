"""Publish and read observed structural facts for one exact project snapshot."""

from uuid import UUID, uuid5

from app.contracts.domain import Evidence, FactStatus, GraphLayer, GraphRecord, Project, Snapshot
from app.db import Database, Entity, UnitOfWork
from app.ingestion.indexer import StructuralIndexer
from app.ingestion.models import IndexLimits, StructuralIndex
from app.projects.service import ProjectError, ProjectService

from .facts import FactsService
from .graph_projection import project_index
from .graph_types import GraphEdge, GraphNode, GraphView, IndexGraphRequest

NODE_PREDICATE = "structure.node"
EDGE_PREDICATE = "structure.edge"
LIMITS = IndexLimits(max_files=256, max_total_bytes=4 * 1024 * 1024, max_records_per_file=256)


def _observation(scope: Snapshot, key: str, source_id: UUID, predicate: str,
                 value: dict, evidence: Evidence) -> GraphRecord:
    return GraphRecord(
        id=uuid5(scope.id, f"{scope.graph_revision}:{key}"), project_id=scope.project_id, snapshot_id=scope.id,
        layer=GraphLayer.STRUCTURAL, subject_id=source_id, predicate=predicate, value=value,
        evidence_ids=(evidence.id,), status=FactStatus.OBSERVED, revision=scope.graph_revision,
    )


def _write(repos: UnitOfWork, scope: Snapshot, graph: GraphView) -> None:
    evidence_written: set[UUID] = set()

    def save_evidence(evidence: Evidence) -> None:
        if evidence.id not in evidence_written:
            if repos.evidence.get(evidence.id) is None:
                repos.evidence.add(evidence)
            evidence_written.add(evidence.id)

    for node in graph.nodes:
        assert node.evidence is not None
        save_evidence(node.evidence)
        if repos.entities.get(node.id) is None:
            repos.entities.add(Entity(
                id=node.id, project_id=scope.project_id, kind=node.kind,
                canonical_key=f"{node.path}:{node.name}:{node.id}",
            ))
        repos.graph.add(_observation(
            scope, f"node:{node.id}", node.id, NODE_PREDICATE,
            node.model_dump(mode="json", exclude={"evidence", "id"}), node.evidence,
        ))
    for number, edge in enumerate(graph.edges):
        save_evidence(edge.evidence)
        repos.graph.add(_observation(
            scope, f"edge:{number}", edge.source_id, EDGE_PREDICATE,
            edge.model_dump(mode="json", exclude={"evidence", "source_id"}), edge.evidence,
        ))


def _read(repos: UnitOfWork, scope: Snapshot) -> GraphView:
    if scope.graph_revision == 0:
        return GraphView(scope=scope, nodes=(), edges=(), truncated=False)
    nodes = []
    edges = []
    evidence: dict[UUID, Evidence] = {}
    for record in repos.graph.layer(scope.id, "structural"):
        if (
            record.layer != GraphLayer.STRUCTURAL
            or record.predicate not in {NODE_PREDICATE, EDGE_PREDICATE}
            or record.revision != scope.graph_revision
            or record.status != FactStatus.OBSERVED
        ):
            continue
        evidence_id = record.evidence_ids[0]
        if evidence_id not in evidence:
            stored = repos.evidence.get(evidence_id)
            if stored is None or stored.snapshot_id != scope.id:
                raise RuntimeError("Structural observation has no snapshot evidence")
            evidence[evidence_id] = stored
        facts = {**record.value, "evidence": evidence[evidence_id]}
        if record.predicate == NODE_PREDICATE:
            nodes.append(GraphNode.model_validate({"id": record.subject_id, **facts}))
        else:
            edges.append(GraphEdge.model_validate({"source_id": record.subject_id, **facts}))
    node_ids = {node.id for node in nodes}
    scoped_edges = [
        edge if edge.target_id is None or edge.target_id in node_ids else edge.model_copy(
            update={"target_id": None, "resolution": "unresolved"},
        )
        for edge in edges if edge.source_id in node_ids
    ]
    return GraphView(
        scope=scope,
        nodes=tuple(sorted(nodes, key=lambda node: (node.path, node.evidence.span.start_line, node.kind, node.id))),
        edges=tuple(sorted(scoped_edges, key=lambda edge: (
            edge.evidence.span.path, edge.evidence.span.start_line, edge.kind, edge.name, edge.source_id,
        ))),
        truncated=scope.state == "partial",
    )


class GraphService:
    def __init__(self, database: Database, projects: ProjectService) -> None:
        self._database = database
        self._projects = projects

    def _scope(self, repos: UnitOfWork, requested: IndexGraphRequest) -> tuple[Project, Snapshot]:
        project = repos.projects.get()
        if project is None:
            raise ProjectError("project_not_found", "Project does not exist", status=404)
        scope = self._projects._board_snapshot(repos, project, requested.snapshot_id, requested.ref, requested.commit_sha)
        if scope.overlay_hash is not None or scope.state == "unavailable":
            raise ProjectError("unsupported_graph_snapshot", "The structural graph requires an available committed snapshot")
        return project, scope

    def get(self, project_id: UUID, requested: IndexGraphRequest) -> GraphView:
        with self._database.read(project_id) as repos:
            _, scope = self._scope(repos, requested)
            return _read(repos, scope)

    def publish_workspace(self, project_id: UUID, requested: IndexGraphRequest) -> GraphView:
        """Also populate Living architecture when an existing index predates this projection."""
        graph = self.index(project_id, requested)
        if graph.nodes:
            with self._database.transaction(project_id) as repos:
                project, current = self._scope(repos, requested)
                if graph.scope != current:
                    raise ProjectError("snapshot_changed", "The graph revision changed", status=409)
                FactsService(self._database, self._projects).publish_index(repos, project, graph)
        return graph

    def index(self, project_id: UUID, requested: IndexGraphRequest) -> GraphView:
        with self._database.read(project_id) as repos:
            project, scope = self._scope(repos, requested)
            if scope.graph_revision:
                return _read(repos, scope)
            previous = repos.graph.cached_index(scope.ref)
        try:
            indexed = StructuralIndexer(project, limits=LIMITS).index(scope, previous=previous)
        except (OSError, ValueError):
            raise ProjectError(
                "graph_index_unavailable", "The committed source could not be indexed within the configured limits",
            ) from None
        return self._publish(project.id, requested, indexed)

    def _publish(self, project_id: UUID, requested: IndexGraphRequest, indexed: StructuralIndex) -> GraphView:
        graph = project_index(indexed)
        with self._database.transaction(project_id) as repos:
            _, current = self._scope(repos, requested)
            if current.graph_revision:
                return _read(repos, current)
            if indexed.snapshot != current:
                raise ProjectError("snapshot_changed", "The snapshot changed during structural indexing")
            if repos.snapshots.get(current.id) is None:
                repos.snapshots.add(current)
            scope = current.model_copy(update={
                "graph_revision": current.graph_revision + 1, "state": "partial" if graph.truncated else "ready",
            })
            from .architecture import invalidate
            invalidate(repos, scope, graph, indexed)
            _write(repos, scope, graph)
            repos.graph.cache_index(indexed)
            self._scope(repos, requested)
            repos.snapshots.publish_graph(scope, expected_revision=current.graph_revision)
            repos.events.append(
                "graph.index.changed", {
                    "state": scope.state, "nodes": len(graph.nodes), "edges": len(graph.edges), "truncated": graph.truncated,
                }, snapshot_id=scope.id, graph_revision=scope.graph_revision,
            )
            return _read(repos, scope)
