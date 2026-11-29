"""Project-scoped knowledge answers over the local Ollama provider."""

from collections.abc import Callable

from app.db import Database
from app.integrations.ollama import LocalModels, ModelUnavailable, OllamaProvider
from app.projects.service import ProjectError

from .ask import AskKnowledge
from .ask_sources import ProjectGrabbers
from .ask_types import AskRequest, KnowledgeAnswer, KnowledgeComparison
from .graph import GraphService
from .history import HistoryService
from app.capabilities.skills import SkillService


class _Unavailable:
    decision_tag = "unavailable"
    chat_tag = "unavailable"

    def choice(self, *_args, **_kwargs):
        raise ModelUnavailable("Local models are unavailable")

    def structured(self, *_args, **_kwargs):
        raise ModelUnavailable("Local models are unavailable")


class KnowledgeService:
    def __init__(self, database: Database, graph: GraphService, skills: SkillService,
                 history: HistoryService, provider_factory: Callable[[], object] | None = None) -> None:
        self._database = database
        self._graph = graph
        self._skills = skills
        self._history = history
        self._provider_factory = provider_factory or OllamaProvider

    def _provider(self):
        try:
            return self._provider_factory()
        except (ModelUnavailable, ValueError):
            return _Unavailable()

    def models(self) -> LocalModels:
        provider = self._provider()
        health = getattr(provider, "health", None)
        if not callable(health):
            return LocalModels(models=())
        return health()

    def _grabbers(self, project_id, request: AskRequest) -> ProjectGrabbers:
        grabbers = ProjectGrabbers(project_id, request, self._database, self._graph, self._skills, self._history)
        grabbers.check()
        return grabbers

    @staticmethod
    def _check(answer: KnowledgeAnswer, request: AskRequest, project_id) -> KnowledgeAnswer:
        scope = answer.scope
        if (scope.id, scope.project_id, scope.ref, scope.commit_sha) != (
            request.snapshot_id, project_id, request.ref, request.commit_sha,
        ) or (answer.history_commit, answer.overlay_hash, answer.overlay_generation) != (
            request.history_commit, request.overlay_hash, request.overlay_generation,
        ):
            raise ProjectError("answer_scope_mismatch", "The answer was outside the requested revision.", status=409)
        return answer

    def ask(self, project_id, request: AskRequest) -> KnowledgeAnswer:
        grabbers = self._grabbers(project_id, request)
        answer = AskKnowledge(self._provider()).run(grabbers, mode="routed")
        return self._check(answer, request, project_id)

    def compare(self, project_id, request: AskRequest) -> KnowledgeComparison:
        grabbers = self._grabbers(project_id, request)
        pair = AskKnowledge(self._provider()).compare(grabbers)
        return KnowledgeComparison(
            scope=pair.scope, baseline=self._check(pair.baseline, request, project_id),
            routed=self._check(pair.routed, request, project_id),
        )
