"""Hosted settings, provider probe and evidence-bound chatbot orchestration."""

from collections.abc import Callable

from app.chat.engine import run_chat
from app.chat.types import ChatReply, ChatRequest, ToolExecutor, ToolOutcome
from app.contracts.domain import Snapshot
from app.db.database import Database
from app.db.operator_settings import (
    OperatorSettingsStore, SecretStore, SecretStoreError,
)
from app.integrations.openai_compatible import (
    OpenAICompatibleProvider, ProviderUnavailable, Transport, operator_allows_nonloopback,
)
from app.knowledge.graph import GraphService
from app.knowledge.graph_types import IndexGraphRequest
from app.projects.service import ProjectError, ProjectService

from .settings import ModelSettingsInput, ModelSettingsView, ProviderProbe

ScopeValidator = Callable[[ChatRequest], Snapshot]


class HostedError(ProjectError):
    """Reuses the existing ProjectError -> ApiError handler in main.py."""


class HostedModelService:
    def __init__(
        self, database: Database, *, settings_store: OperatorSettingsStore | None = None,
        secret_store: SecretStore | None = None, transport: Transport | None = None,
        graph_service: GraphService | None = None, project_service: ProjectService | None = None,
        scope_validator: ScopeValidator | None = None, tool_executor: ToolExecutor | None = None,
        allow_nonloopback: bool | None = None,
    ) -> None:
        self._database = database
        self._settings = settings_store or OperatorSettingsStore(database)
        self._secrets = secret_store or SecretStore(database.path)
        self._transport = transport
        self._graphs = graph_service
        self._projects = project_service
        self._scope_validator = scope_validator
        self._executor = tool_executor or _deny_all_tools
        self._allow_nonloopback = allow_nonloopback

    @property
    def _nonloopback(self) -> bool:
        return operator_allows_nonloopback() if self._allow_nonloopback is None else self._allow_nonloopback

    def settings(self) -> ModelSettingsView:
        row = self._settings.get()
        configured = False
        if row.key_hint is not None:
            key = self._secrets.read()
            configured = key is not None and self._secrets.hint(key.get_secret_value()) == row.key_hint
        return ModelSettingsView(
            configured=configured, provider=row.provider, base_url=row.base_url,
            model=row.model, key_hint=row.key_hint, updated_at=row.updated_at,
        )

    def save(self, request: ModelSettingsInput) -> ModelSettingsView:
        key = request.api_key.get_secret_value()
        try:
            # Validate origin, model and timeout policy before persisting any secret.
            OpenAICompatibleProvider(
                base_url=request.base_url, model=request.model, api_key=request.api_key,
                allow_nonloopback=self._nonloopback,
            )
            hint = self._secrets.write(key)
            self._settings.save(
                provider=request.provider, base_url=request.base_url, model=request.model, key_hint=hint,
            )
        except (ProviderUnavailable, SecretStoreError) as error:
            self._secrets.clear()
            raise HostedError("provider_settings_invalid", "The hosted provider settings were rejected") from error
        return self.settings()

    def delete(self) -> ModelSettingsView:
        self._secrets.clear()
        self._settings.clear()
        return self.settings()

    def _provider(self) -> OpenAICompatibleProvider:
        row = self._settings.get()
        key = self._secrets.read()
        if key is None or row.base_url is None or row.model is None or row.key_hint is None:
            raise HostedError("provider_unconfigured", "No hosted model is configured", status=409)
        if self._secrets.hint(key.get_secret_value()) != row.key_hint:
            raise HostedError("provider_settings_inconsistent", "The hosted model key changed", status=409)
        try:
            return OpenAICompatibleProvider(
                base_url=row.base_url, model=row.model, api_key=key,
                transport=self._transport, allow_nonloopback=self._nonloopback,
            )
        except ProviderUnavailable as error:
            raise HostedError("provider_origin_invalid", "The hosted provider origin is not permitted") from error

    def probe(self) -> ProviderProbe:
        if not self.settings().configured:
            return ProviderProbe(ok=False, detail="provider_unconfigured", latency_ms=0)
        try:
            result = self._provider().probe()
        except (HostedError, ProviderUnavailable) as error:
            detail = error.code if isinstance(error, ProviderUnavailable) else "provider_unconfigured"
            return ProviderProbe(ok=False, detail=detail, latency_ms=0)
        return ProviderProbe(ok=result.ok, detail=result.detail, latency_ms=result.latency_ms)

    def _validate_scope(self, request: ChatRequest) -> Snapshot:
        if self._scope_validator is not None:
            return self._scope_validator(request)
        if self._projects is None:
            raise HostedError(
                "scope_validator_unavailable", "Wire project_service or a scope_validator into the hosted service",
                status=503,
            )
        projects = self._projects.projects()
        if len(projects) != 1:
            raise ProjectError("scope_denied", "Select exactly one project for the hosted chatbot")
        project = projects[0]
        with self._database.read(project.id) as repos:
            if self._graphs is not None:
                _, scope = self._graphs._scope(repos, IndexGraphRequest(
                    snapshot_id=request.snapshot_id, ref=request.ref, commit_sha=request.commit_sha,
                ))
                return scope
            return self._projects._board_snapshot(
                repos, project, request.snapshot_id, request.ref, request.commit_sha,
            )

    def chat(self, request: ChatRequest) -> ChatReply:
        scope = self._validate_scope(request)
        if not self.settings().configured:
            return ChatReply(
                answer="The hosted model is not configured. Add a provider in Settings.",
                tool_calls=(), scope=scope, stopped_reason="unavailable",
                usage={"input_tokens": None, "output_tokens": None, "model": "none"},
            )
        return run_chat(request, provider=self._provider(), executor=self._executor, scope=scope)


def _deny_all_tools(name: str, arguments: dict, scope: Snapshot) -> ToolOutcome:
    """Fail closed when the lead has not wired a real tool executor."""
    return ToolOutcome(status="failed", summary="tool_unavailable")
