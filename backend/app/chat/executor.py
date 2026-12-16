"""In-process GraphSync tools for the hosted chatbot, bound to one snapshot."""

from uuid import UUID

from pydantic import JsonValue

from app.contracts.domain import Snapshot
from app.db import Database
from app.integrations.graph_mcp import _near_edges, _node, _steps
from app.knowledge.ask_service import KnowledgeService
from app.knowledge.ask_types import AskRequest
from app.knowledge.graph import GraphService
from app.knowledge.graph_types import IndexGraphRequest
from app.knowledge.source_edit import GraphSourceService
from app.projects.service import ProjectError

from .types import ToolOutcome, ToolScopeDenied


class GraphToolExecutor:
    """Executes only the five allowlisted read tools, never model-supplied code."""

    def __init__(self, database: Database, graph: GraphService, knowledge: KnowledgeService) -> None:
        self._database = database
        self._graph = graph
        self._sources = GraphSourceService(database, graph)
        self._knowledge = knowledge

    @staticmethod
    def _request(scope: Snapshot) -> IndexGraphRequest:
        return IndexGraphRequest(snapshot_id=scope.id, ref=scope.ref, commit_sha=scope.commit_sha)

    def _check(self, scope: Snapshot) -> None:
        request = self._request(scope)
        with self._database.read(scope.project_id) as repos:
            _, current = self._graph._scope(repos, request)
        if (current.id, current.project_id, current.ref, current.commit_sha) != (
            scope.id, scope.project_id, scope.ref, scope.commit_sha,
        ):
            raise ToolScopeDenied("The bound branch revision changed")

    def __call__(self, name: str, arguments: dict[str, JsonValue], scope: Snapshot) -> ToolOutcome:
        self._check(scope)
        try:
            if name == "lookup_symbol":
                return self._lookup(arguments, scope)
            if name == "symbol_references":
                return self._references(arguments, scope)
            if name == "trace_relationships":
                return self._trace(arguments, scope)
            if name == "read_source":
                return self._read_source(arguments, scope)
            if name == "ask_knowledge":
                return self._ask(arguments, scope)
        except ProjectError as error:
            if error.code in {"snapshot_changed", "scope_mismatch", "revision_outside_branch", "source_access_denied"}:
                raise ToolScopeDenied(error.code) from None
            return ToolOutcome(status="failed", summary=error.code)
        except (ValueError, KeyError, TypeError):
            return ToolOutcome(status="failed", summary="invalid_arguments")
        return ToolOutcome(status="failed", summary="unknown_tool")

    def _view(self, scope: Snapshot):
        return self._graph.get(scope.project_id, self._request(scope))

    @staticmethod
    def _short(text: str, limit: int = 320) -> str:
        return " ".join(text.split())[:limit]

    def _lookup(self, arguments: dict[str, JsonValue], scope: Snapshot) -> ToolOutcome:
        query = str(arguments["query"]).casefold()
        limit = int(arguments.get("limit", 12))
        view = self._view(scope)
        matches = [node for node in view.nodes if query in node.name.casefold() or query in node.path.casefold()]
        matches.sort(key=lambda node: (node.name.casefold() != query, node.path, node.name, str(node.id)))
        if not matches:
            return ToolOutcome(status="empty", summary="No matching symbols at this revision.")
        rows = [f"{node.name} at {node.path}:{node.evidence.span.start_line if node.evidence else '?'}"
                for node in matches[:4]]
        return ToolOutcome(status="ok", summary=f"{len(matches)} matches. " + "; ".join(rows))

    def _references(self, arguments: dict[str, JsonValue], scope: Snapshot) -> ToolOutcome:
        view = self._view(scope)
        node = _node(view, UUID(str(arguments["node_id"])))
        edges = _near_edges(view, node.id, str(arguments.get("direction", "incoming")))  # type: ignore[arg-type]
        if not edges:
            return ToolOutcome(status="empty", summary=f"No {arguments.get('direction', 'incoming')} references for {node.name}.")
        names = {item.id: item.name for item in view.nodes}
        rows = [f"{names.get(edge.source_id, '?')} -{edge.kind}-> {names.get(edge.target_id, edge.name)}"
                for edge in edges[:4]]
        return ToolOutcome(status="ok", summary=f"{len(edges)} references. " + "; ".join(rows))

    def _trace(self, arguments: dict[str, JsonValue], scope: Snapshot) -> ToolOutcome:
        view = self._view(scope)
        node = _node(view, UUID(str(arguments["node_id"])))
        result = _steps(
            view, node.id,
            str(arguments.get("direction", "incoming")),  # type: ignore[arg-type]
            int(arguments.get("depth", 2)), int(arguments.get("limit", 12)),
        )
        paths = result["paths"]
        if not paths:
            return ToolOutcome(status="empty", summary=f"No bounded paths from {node.name}.")
        rows = [f"{step['node']['name']} (depth {step['depth']})" for step in paths[:4]]
        capped = " capped" if result["capped"] else ""
        return ToolOutcome(status="ok", summary=f"{len(paths)} paths{capped}. " + "; ".join(rows))

    def _read_source(self, arguments: dict[str, JsonValue], scope: Snapshot) -> ToolOutcome:
        source = self._sources.get(scope.project_id, self._request(scope), UUID(str(arguments["evidence_id"])))
        if (source.scope.id, source.scope.project_id, source.scope.ref, source.scope.commit_sha) != (
            scope.id, scope.project_id, scope.ref, scope.commit_sha,
        ):
            raise ToolScopeDenied("source_outside_scope")
        return ToolOutcome(
            status="ok",
            summary=f"{source.path}:{source.range.start_line}. {self._short(source.text)}",
        )

    def _ask(self, arguments: dict[str, JsonValue], scope: Snapshot) -> ToolOutcome:
        answer = self._knowledge.ask(scope.project_id, AskRequest(
            snapshot_id=scope.id, ref=scope.ref, commit_sha=scope.commit_sha,
            question=str(arguments["question"]),
        ))
        if (answer.scope.id, answer.scope.project_id, answer.scope.ref, answer.scope.commit_sha) != (
            scope.id, scope.project_id, scope.ref, scope.commit_sha,
        ):
            raise ToolScopeDenied("answer_outside_scope")
        return ToolOutcome(
            status="empty" if answer.unresolved else "ok",
            summary=self._short(answer.answer),
        )
