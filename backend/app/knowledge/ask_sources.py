"""Read bounded evidence from services at an authenticated project revision."""

from collections.abc import Iterable
from hashlib import sha256
import json
import re
from uuid import UUID

from app.capabilities.skills import SkillScopeRequest, SkillService
from app.cognition.redaction import redact_excerpt
from app.db import Database
from app.projects.service import ProjectError
from .ask_types import AnswerEvidence, AskRequest, Source
from .graph import GraphService
from .history import HistoryService
from .graph_types import IndexGraphRequest
from .search import GraphSearchRequest, GraphSearchService
from .source_edit import GraphSourceService


def safe(value: str, limit: int) -> str:
    return redact_excerpt(value)[0][:limit]


def _ranked(rows: Iterable[AnswerEvidence], query: AskRequest) -> list[AnswerEvidence]:
    terms = set(re.findall(r"[a-z0-9_]{3,}", query.question.casefold())) - {
        "what", "who", "where", "which", "how", "does", "the", "for", "and", "this", "are", "was",
    }
    def score(row: AnswerEvidence) -> int:
        words = f"{row.title} {row.path or ''} {row.text}".casefold()
        return sum(term in words for term in terms)
    return sorted(rows, key=score, reverse=True)[:4]


class ProjectGrabbers:
    def __init__(self, project: UUID, query: AskRequest, database: Database, graph: GraphService,
                 skills: SkillService, history: HistoryService):
        self.project = project
        self.query = query
        self.database = database
        self.graph = graph
        self.skills = skills
        self.history = history
        self.scope_request = IndexGraphRequest(snapshot_id=query.snapshot_id, ref=query.ref, commit_sha=query.commit_sha)
        self.commit = query.history_commit or query.commit_sha
        with database.read(project) as repos:
            _, self.scope = graph._scope(repos, self.scope_request)
        self.special = bool(query.overlay_hash or self.commit != query.commit_sha)
        self.sources: dict[Source, str] = {
            "semantic": "Knowledge map, feature descriptions and inferred relationships",
            "git": "Commits, branches, changes and diffs",
        }
        if not self.special:
            self.sources.update(code="Exact source and structural dependencies",
                                tasks="Recorded task and verification events", skills="Reviewed available project skills")
        self._memo: dict[Source, tuple[AnswerEvidence, ...]] = {}

    def check(self) -> None:
        with self.database.read(self.project) as repos:
            self.graph._scope(repos, self.scope_request)
        if self.special:
            self._map()  # checks reachability or the exact provisional generation again

    def get(self, source: Source) -> tuple[AnswerEvidence, ...]:
        if source not in self.sources:
            raise ProjectError("source_denied", "The source is outside this knowledge request", status=403)
        if source not in self._memo:
            methods = {"code": self._code, "git": self._git, "tasks": self._tasks,
                       "skills": self._skills, "semantic": self._semantic}
            self._memo[source] = tuple(_ranked(methods[source](), self.query))
        return self._memo[source]

    def _history(self) -> HistoryService:
        return self.history

    def _map(self):
        return self._history().get_map(self.project, self.query.ref, self.commit, self.query.overlay_hash,
                                       overlay_generation=self.query.overlay_generation)

    def _semantic(self):
        for item in self._map().items:
            if item.status == "disputed" or (self.query.focus_path and item.path != self.query.focus_path):
                continue
            key = f"{self.commit}/{self.query.overlay_hash or '-'}/{item.id}/{item.content_hash}"
            yield AnswerEvidence(id="map-" + sha256(key.encode()).hexdigest()[:24], source="semantic",
                                 title=safe(item.name, 160), text=safe(f"{item.status}: {item.description}\n{item.excerpt}", 768),
                                 path=item.path, line=item.start_line)

    def _code(self):
        q = self.query
        request = GraphSearchRequest(**self.scope_request.model_dump(), query=(q.focus_path or q.question)[:256], limit=12)
        search = GraphSearchService(self.graph).search(self.project, request)
        sources = GraphSourceService(self.database, self.graph)
        graph = self.graph.get(self.project, self.scope_request)
        names = {node.id: node.name for node in graph.nodes}
        seen = set()
        for hit in search.hits:
            node = hit.node
            if not node.evidence or (q.focus_path and node.path != q.focus_path):
                continue
            if node.evidence.id in seen:
                continue
            try:
                excerpt = sources.get(self.project, self.scope_request, node.evidence.id)
            except ProjectError as error:
                if error.code in {"source_access_denied", "source_language_unsupported", "source_range_too_large",
                                  "source_limit_exceeded", "source_type_denied"}:
                    continue
                raise
            seen.add(node.evidence.id)
            yield AnswerEvidence(id=str(node.evidence.id), source="code", title=safe(node.name, 160),
                                 path=node.path, line=excerpt.range.start_line, text=safe(excerpt.text, 768))
            for edge in graph.edges:
                if node.id not in (edge.source_id, edge.target_id) or edge.kind == "contains":
                    continue
                if edge.evidence.id in seen or not edge.evidence.span:
                    continue
                span = edge.evidence.span
                if q.focus_path and span.path != q.focus_path:
                    continue
                seen.add(edge.evidence.id)
                relation = f"{names.get(edge.source_id, '?')} → {edge.kind} → {names.get(edge.target_id, edge.name)}"
                yield AnswerEvidence(id=str(edge.evidence.id), source="code", title=safe(relation, 160),
                                     text=safe(f"{edge.resolution}: {relation}", 768), path=span.path, line=span.start_line)
                if len(seen) >= 8:
                    return
            if len(seen) >= 8:
                return

    def _git(self):
        history = self._history()
        q = self.query
        if q.overlay_hash:
            self._map()
        detail = history.detail(self.project, q.ref, self.commit, overlay=q.overlay_hash)
        if not q.focus_path:
            if detail.patch:
                key = f"{q.ref}/{self.commit}/{q.overlay_hash or ''}/{detail.patch}"
                yield AnswerEvidence(id="diff-" + sha256(key.encode()).hexdigest()[:24], source="git",
                                     title="Worktree diff" if q.overlay_hash else "Commit diff",
                                     text=safe(detail.patch, 768))
        elif q.focus_path in detail.paths:
            yield AnswerEvidence(id=f"change-{self.commit}-{q.overlay_hash or 'commit'}-{q.focus_path}", source="git",
                                 title=q.focus_path, path=q.focus_path,
                                 text=f"{q.focus_path} changed in the selected {'worktree' if q.overlay_hash else 'commit'}.")
        if not q.overlay_hash:
            for entry in history.commits_at(self.project, q.ref, self.commit)[:6]:
                if q.focus_path:
                    continue
                yield AnswerEvidence(id=entry.sha, source="git", title=safe(entry.subject, 160),
                                     text=safe(f"{entry.sha} by {entry.author}: {entry.subject}", 768))

    def _tasks(self):
        with self.database.read(self.project) as repos:
            latest = repos.events.head()
            events = repos.events.after(max(latest - 256, 0), limit=256)
        for event in reversed(events):
            if event.snapshot_id != self.scope.id or event.kind not in {
                "task.changed", "verification.completed", "agent.state.changed", "merge.published",
            }:
                continue
            details = {key: event.payload[key] for key in ("task_id", "action", "stage", "execution_state",
                       "integration_state", "reason_code", "title") if key in event.payload}
            yield AnswerEvidence(id=f"event-{event.seq}", source="tasks", title=event.kind,
                                 text=safe(f"{event.timestamp.isoformat()} {json.dumps(details)}", 768))

    def _skills(self):
        scope = SkillScopeRequest(**self.scope_request.model_dump())
        for entry in self.skills.list(self.project, scope).entries:
            if entry.enabled and not entry.review_required:
                yield AnswerEvidence(id=f"{entry.id}@{entry.content_hash}", source="skills", path=entry.path,
                                     title=safe(entry.name, 160), text=safe(entry.purpose, 768))
