"""Wire types for hosted model settings; the API key is write-only."""

from typing import Annotated, Literal

from pydantic import Field, SecretStr

from app.contracts.domain import Contract, Nonnegative, UtcTimestamp

ProviderName = Literal["openai-compatible"]
BaseUrl = Annotated[str, Field(min_length=8, max_length=256)]
ModelId = Annotated[str, Field(min_length=1, max_length=128)]
ApiKey = Annotated[SecretStr, Field(min_length=8, max_length=512)]


class ModelSettingsInput(Contract):
    """Operator input. ``api_key`` is a SecretStr so it cannot leak through reprs."""

    provider: ProviderName
    base_url: BaseUrl
    model: ModelId
    api_key: ApiKey


class ModelSettingsView(Contract):
    """Safe projection: no key, only ``key_hint`` (last four characters)."""

    configured: bool
    provider: ProviderName | None = None
    base_url: str | None = None
    model: str | None = None
    key_hint: str | None = None
    updated_at: UtcTimestamp | None = None


class ProviderProbe(Contract):
    ok: bool
    detail: str
    latency_ms: Nonnegative
