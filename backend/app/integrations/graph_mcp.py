"""Read-only GraphSync tools, resources, and prompt over MCP stdio."""

from collections import Counter, defaultdict, deque
from contextlib import closing
from http.client import HTTPConnection, HTTPException
import json
import os
import re
from typing import Annotated, Any, Literal
from urllib.parse import urlencode
from uuid import UUID

from pydantic import Field, SecretStr, StringConstraints, ValidationError

from ..contracts.domain import BranchRef, CommitSha, ContentHash, Contract, Snapshot
from ..knowledge.ask_types import AskRequest, KnowledgeAnswer
from ..knowledge.graph_types import GraphEdge, GraphNode, GraphView
from ..knowledge.overlay import GraphOverlayView
from ..knowledge.source_edit import MAX_REPLACEMENT_BYTES, GraphEditPreview, GraphEditPreviewRequest, GraphSourceView

RESOURCE_URI = "graphsync://scope/graph-facts"
_MAX_BODY = 4 * 1024 * 1024
_MAX_EDGE_SCANS = 2_000
_DEPENDENCIES = {"call", "import", "export"}

Query = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
Limit = Annotated[int, Field(ge=1, le=25, strict=True)]
Depth = Annotated[int, Field(ge=1, le=3, strict=True)]
Direction = Literal["incoming", "outgoing"]
Replacement = Annotated[str, Field(max_length=MAX_REPLACEMENT_BYTES)]


class MCPBinding(Contract):
    project_id: UUID
    snapshot_id: UUID
    ref: BranchRef
    commit_sha: CommitSha
    port: Annotated[int, Field(ge=1, le=65535)] = 8000
    token: SecretStr

    @classmethod
    def from_environment(cls) -> "MCPBinding":
        token = os.environ.get("GRAPHSYNC_API_TOKEN", "")
        if re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,512}", token) is None:
            raise ValueError("Set a GraphSync local API token before starting MCP")
        return cls(
            project_id=os.environ.get("GRAPHSYNC_MCP_PROJECT"),
            snapshot_id=os.environ.get("GRAPHSYNC_MCP_SNAPSHOT"),
            ref=os.environ.get("GRAPHSYNC_MCP_REF"),
            commit_sha=os.environ.get("GRAPHSYNC_MCP_COMMIT"),
            port=os.environ.get("GRAPHSYNC_API_PORT", "8000"),
            token=token,
        )


class LocalGraphAPI:
    def __init__(self, binding: MCPBinding) -> None:
        self.binding = binding

    def graph(self) -> GraphView:
        view = self._request(GraphView)
        binding = self.binding
        for item in (*view.nodes, *view.edges):
            evidence = item.evidence
            if evidence is not None and (evidence.project_id, evidence.snapshot_id) != (
                binding.project_id, binding.snapshot_id,
            ):
                raise ValueError("The returned graph includes evidence outside the bound snapshot")
        return view

    def source(self, evidence_id: UUID) -> GraphSourceView:
        view = self._request(GraphSourceView, suffix="/source", evidence_id=evidence_id)
        if (
            view.evidence.id != evidence_id or view.evidence.project_id != self.binding.project_id
            or view.evidence.snapshot_id != self.binding.snapshot_id
        ):
            raise ValueError("The returned source is outside the bound evidence")
        return view

    def shadow_graph(self, session_id: UUID) -> GraphOverlayView:
        view = self._request(GraphOverlayView, suffix=f"/overlays/{session_id}")
        if view.session_id != session_id or any(record.span.path != view.path for record in view.records):
            raise ValueError("The returned shadow graph is outside the requested editor session")
        return view

    def ask(self, question: str) -> KnowledgeAnswer:
        binding = self.binding
        request = AskRequest(
            snapshot_id=binding.snapshot_id, ref=binding.ref, commit_sha=binding.commit_sha, question=question,
        )
        answer = self._request(KnowledgeAnswer, suffix="/ask", body=request.model_dump_json(), timeout=180)
        if answer.scope.id != binding.snapshot_id or answer.overlay_hash is not None:
            raise ValueError("The answer is outside the bound committed revision")
        return answer

    def preview(self, evidence_id: UUID, expected_content_hash: str, replacement: str) -> GraphEditPreview:
        try:
            length = len(replacement.encode("utf-8"))
        except UnicodeError:
            raise ValueError("Replacement must be UTF-8 text") from None
        if length > MAX_REPLACEMENT_BYTES:
            raise ValueError("Replacement exceeds the preview byte limit")
        binding = self.binding
        request = GraphEditPreviewRequest(
            snapshot_id=binding.snapshot_id, ref=binding.ref, commit_sha=binding.commit_sha,
            evidence_id=evidence_id, expected_content_hash=expected_content_hash, replacement=replacement,
        )
        preview = self._request(GraphEditPreview, suffix="/edits/preview", body=request.model_dump_json())
        if preview.evidence_id != evidence_id:
            raise ValueError("The returned preview is outside the bound evidence")
        return preview

    def _request[T: (GraphView, GraphSourceView, GraphEditPreview, GraphOverlayView, KnowledgeAnswer)](
        self, model: type[T], *, suffix: str = "", evidence_id: UUID | None = None, body: str | None = None,
        timeout: int = 5,
    ) -> T:
        binding = self.binding
        path = f"/api/v1/projects/{binding.project_id}/knowledge/graph{suffix}"
        if body is None:
            parameters = {"snapshot": str(binding.snapshot_id), "ref": binding.ref, "commit": binding.commit_sha}
            if evidence_id is not None:
                parameters["evidence"] = str(evidence_id)
            path += f"?{urlencode(parameters)}"
        headers = {"Authorization": f"Bearer {binding.token.get_secret_value()}", "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            # Connect directly to IPv4 loopback. The client accepts neither redirects nor proxy settings.
            with closing(HTTPConnection("127.0.0.1", binding.port, timeout=timeout)) as connection:
                connection.request("GET" if body is None else "POST", path, headers=headers,
                                   body=body.encode("utf-8") if body is not None else None)
                with connection.getresponse() as response:
                    if response.status in (401, 403):
                        raise ValueError("The local API denied the GraphSync MCP request")
                    if response.status in (404, 409, 422):
                        raise ValueError("The requested data did not match the bound revision and evidence")
                    if response.status == 413:
                        raise ValueError("The requested source or preview exceeds the local API limit")
                    if response.status != 200:
                        raise ValueError("The local API did not return scoped data")
                    data = response.read(_MAX_BODY + 1)
        except (OSError, HTTPException, UnicodeError):
            raise ValueError("The local GraphSync API could not be reached") from None
        if len(data) > _MAX_BODY:
            raise ValueError("The local API response exceeded the GraphSync MCP limit")
        try:
            result = model.model_validate_json(data)
        except ValidationError:
            raise ValueError("The local API returned invalid graph data") from None
        scope: Snapshot = result.scope
        if (
            (scope.project_id, scope.id, scope.ref, scope.commit_sha)
            != (binding.project_id, binding.snapshot_id, binding.ref, binding.commit_sha)
            or scope.overlay_hash is not None or scope.state == "unavailable"
        ):
            raise ValueError("The returned graph is outside the bound committed snapshot")
        return result


def _scope(view: GraphView) -> dict:
    scope = view.scope
    return {
        "project_id": str(scope.project_id), "snapshot_id": str(scope.id), "ref": scope.ref,
        "commit_sha": scope.commit_sha, "graph_revision": scope.graph_revision, "state": scope.state,
        "graph_partial": view.truncated or scope.state == "partial",
    }


def _node(view: GraphView, node_id: UUID) -> GraphNode:
    node = next((node for node in view.nodes if node.id == node_id), None)
    if node is None:
        raise ValueError("The requested node is not present in the bound graph")
    return node


def _near_edges(view: GraphView, node_id: UUID, direction: Direction) -> tuple[GraphEdge, ...]:
    return tuple(
        edge for edge in view.edges if (edge.source_id if direction == "outgoing" else edge.target_id) == node_id
    )


def _steps(view: GraphView, node_id: UUID, direction: Direction, depth: int, limit: int) -> dict:
    nodes = {node.id: node for node in view.nodes}
    connections = defaultdict(list)
    unattributed = 0
    for edge in view.edges:
        if edge.kind not in _DEPENDENCIES:
            continue
        attached = edge.target_id if direction == "incoming" else edge.source_id
        if attached in nodes:
            connections[attached].append(edge)
        else:
            unattributed += 1

    current = deque([(node_id, ())])
    visited = {node_id}
    paths = []
    unresolved = inspected = 0
    capped = False
    while current and inspected < _MAX_EDGE_SCANS:
        previous, path = current.popleft()
        if len(path) == depth:
            continue
        for edge in connections[previous]:
            if inspected == _MAX_EDGE_SCANS:
                capped = True
                break
            inspected += 1
            target = edge.source_id if direction == "incoming" else edge.target_id
            if target not in nodes or edge.resolution == "unresolved":
                unresolved += 1
                continue
            if target in visited:
                continue
            if len(paths) == limit:
                capped = True
                continue
            visited.add(target)
            steps = (*path, edge)
            paths.append({
                "node": nodes[target].model_dump(mode="json"), "depth": len(steps),
                "steps": [step.model_dump(mode="json") for step in steps],
            })
            current.append((target, steps))
    if current:
        capped |= any(len(path) < depth and connections[node] for node, path in current)
    return {
        "paths": paths, "unresolved_edges": unresolved, "unattributed_edges": unattributed,
        "inspected_edges": inspected, "capped": capped,
    }


def build_server(binding: MCPBinding):
    from mcp.server import MCPServer
    from mcp.types import ToolAnnotations

    api = LocalGraphAPI(binding)
    annotations = ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False,
    )
    ask_annotations = ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False,
    )
    server = MCPServer(
        "GraphSync", version="1.0.0", log_level="ERROR", subscriptions=False,
        instructions="Read evidence only from the operator-bound committed revision.",
    )

    @server.tool(annotations=annotations)
    def lookup_symbol(query: Query, limit: Limit = 12) -> dict[str, Any]:
        """Search file names, definitions, routes, and tests in the bound graph."""
        view = api.graph()
        needle = query.casefold()
        matches = [node for node in view.nodes if needle in node.name.casefold() or needle in node.path.casefold()]
        matches.sort(key=lambda node: (
            node.name.casefold() != needle, not node.name.casefold().startswith(needle), node.path, node.name, node.id,
        ))
        return {
            "scope": _scope(view), "matches": [node.model_dump(mode="json") for node in matches[:limit]],
            "matched": len(matches), "capped": len(matches) > limit,
        }

    @server.tool(annotations=annotations)
    def symbol_references(node_id: UUID, direction: Direction = "incoming", limit: Limit = 12) -> dict[str, Any]:
        """Return direct incoming or outgoing relationships with source evidence."""
        view = api.graph()
        node = _node(view, node_id)
        edges = _near_edges(view, node.id, direction)
        nodes = {node.id for node in view.nodes}
        unresolved = sum(edge.resolution == "unresolved" or (
            edge.target_id if direction == "outgoing" else edge.source_id
        ) not in nodes for edge in edges)
        return {
            "scope": _scope(view), "direction": direction,
            "references": [edge.model_dump(mode="json") for edge in edges[:limit]],
            "matched": len(edges), "unresolved_edges": unresolved, "capped": len(edges) > limit,
        }

    @server.tool(annotations=annotations)
    def trace_relationships(
        node_id: UUID, direction: Direction = "incoming", depth: Depth = 2, limit: Limit = 12,
    ) -> dict[str, Any]:
        """Trace bounded directed calls, imports, and re-exports with evidence for every step."""
        view = api.graph()
        node = _node(view, node_id)
        return {"scope": _scope(view), "direction": direction, **_steps(view, node.id, direction, depth, limit)}

    @server.tool(annotations=ask_annotations)
    def ask_knowledge(question: Question) -> KnowledgeAnswer:
        """Answer a question from cited evidence at the bound committed revision."""
        return api.ask(question)

    @server.tool(annotations=annotations)
    def read_source(evidence_id: UUID) -> GraphSourceView:
        """Read the bounded committed excerpt identified by graph evidence."""
        return api.source(evidence_id)

    @server.tool(annotations=annotations)
    def read_shadow_graph(session_id: UUID) -> GraphOverlayView:
        """Read the latest unsaved file analysis for an existing editor session in scope."""
        return api.shadow_graph(session_id)

    @server.tool(annotations=annotations)
    def preview_edit(evidence_id: UUID, expected_content_hash: ContentHash, replacement: Replacement) -> GraphEditPreview:
        """Return a diff and syntax check for evidence-bound replacement text without writing it."""
        return api.preview(evidence_id, expected_content_hash, replacement)

    @server.resource(RESOURCE_URI, mime_type="application/json")
    def graph_facts() -> str:
        """Read scoped structural counts and the first 25 evidence-backed records of each type."""
        view = api.graph()
        return json.dumps({
            "scope": _scope(view), "node_counts": dict(Counter(node.kind for node in view.nodes)),
            "edge_counts": dict(Counter(edge.kind for edge in view.edges)),
            "nodes": [node.model_dump(mode="json") for node in view.nodes[:25]],
            "relationships": [edge.model_dump(mode="json") for edge in view.edges[:25]],
            "capped": len(view.nodes) > 25 or len(view.edges) > 25,
        })

    @server.prompt()
    def explain_scope() -> str:
        """Get a read-only outline for explaining the current code structure."""
        return (
            "Explain the code structure for the operator-bound revision. Use GraphSync evidence for every claim, "
            "quote repository-relative source paths with line ranges, and identify unresolved relationships."
        )

    @server.prompt()
    def assess_impact() -> str:
        """Get a checklist for assessing dependencies at the bound revision."""
        return (
            "Identify the affected symbol and separate incoming callers from outgoing dependencies. "
            "Cite the revision and source range for each observed step. Label heuristic relationships, "
            "unresolved targets, and any depth or coverage limits."
        )

    @server.prompt()
    def review_edit_preview() -> str:
        """Get a checklist for reviewing a dry-run edit with optional shadow evidence."""
        return (
            "Review the evidence-bound replacement diff and syntax result. If the operator supplied an editor "
            "session, label its unsaved evidence by generation and buffer hash. Distinguish syntax from behavior, "
            "cite source ranges, and state which checks are still needed."
        )

    return server


def main() -> None:
    try:
        binding = MCPBinding.from_environment()
    except ValueError:
        raise SystemExit("Configure the GraphSync MCP project, snapshot, ref, commit, and local API token.") from None
    try:
        server = build_server(binding)
    except ImportError:
        raise SystemExit("Install GraphSync with the optional MCP SDK to run the stdio server.") from None
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
