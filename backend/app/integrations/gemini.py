"""A request-budgeted backend client for the Gemini Developer API."""

from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
import os
import re
from threading import Lock
from time import perf_counter
from typing import Literal
from uuid import uuid4

from ..contracts.domain import Usage
from ..contracts.ports import ModelLimits
from .health import Probe

GeminiState = Literal[
    "completed", "incomplete", "invalid_input", "unavailable",
    "provider_error", "budget_exhausted", "quota_exhausted",
]


@dataclass(frozen=True)
class GeminiResult:
    state: GeminiState
    text: str | None = None
    usage: Usage | None = None
    finish_reason: str | None = None
    provider_status: int | None = None
    model_version: str | None = None
    thought_tokens: int | None = None
    total_tokens: int | None = None


def _valid_model(model: str) -> bool:
    return bool(re.fullmatch(r"gemini-[a-z0-9][a-z0-9.-]{0,95}", model)) and not model.endswith("-latest")


def _configuration() -> tuple[str, str]:
    return os.getenv("GEMINI_API_KEY", "").strip(), os.getenv("GRAPHSYNC_GEMINI_MODEL", "").strip()


def _known_count(value: int | None) -> int | None:
    return value if value is not None and value >= 0 else None


def probe_gemini() -> Probe:
    try:
        sdk_version = version("google-genai")
    except PackageNotFoundError:
        return Probe("gemini", "unavailable", "Install the optional Gemini SDK to enable this adapter.")
    key, model = _configuration()
    if not key or not _valid_model(model):
        return Probe("gemini", "unavailable", "Set a server-side API key and an exact Gemini model ID.", sdk_version)
    return Probe("gemini", "configured", "Configuration is present. Provider access has not been checked.", sdk_version)


class GeminiAdapter:
    """One instance owns the complete request budget for one operation."""

    def __init__(self, *, api_key: str, model: str, limits: ModelLimits) -> None:
        if not api_key.strip() or not _valid_model(model):
            raise ValueError("An API key and exact Gemini model ID are required.")
        self._api_key = api_key.strip()
        self._model = model
        self._limits = limits
        self._requests_used = 0
        self._quota_exhausted = False
        self._lock = Lock()

    @classmethod
    def from_environment(cls, limits: ModelLimits) -> "GeminiAdapter | None":
        key, model = _configuration()
        if not key or not _valid_model(model):
            return None
        return cls(api_key=key, model=model, limits=limits)

    @property
    def requests_used(self) -> int:
        with self._lock:
            return self._requests_used

    def generate(self, prompt: str, *, category: str) -> GeminiResult:
        try:
            size = len(prompt.encode("utf-8"))
        except UnicodeEncodeError:
            return GeminiResult("invalid_input")
        if not size or size > self._limits.max_input_bytes:
            return GeminiResult("invalid_input")

        # Dispatch serially so a quota rejection stops every later request in this budget.
        with self._lock:
            if self._quota_exhausted:
                return GeminiResult("quota_exhausted")
            if self._requests_used >= self._limits.max_requests:
                return GeminiResult("budget_exhausted")
            return self._dispatch(prompt, category)

    def _dispatch(self, prompt: str, category: str) -> GeminiResult:
        try:
            from google import genai
            from google.genai import errors, types
            import httpx2
        except ImportError:
            return GeminiResult("unavailable")

        options = types.HttpOptions(
            base_url="https://generativelanguage.googleapis.com/",
            api_version="v1",
            timeout=20_000,
            retry_options=types.HttpRetryOptions(attempts=1),
            client_args={"follow_redirects": False, "trust_env": False},
        )
        config = types.GenerateContentConfig(
            max_output_tokens=self._limits.max_output_tokens,
            candidate_count=1,
            automatic_continuation=False,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        try:
            client = genai.Client(api_key=self._api_key, enterprise=False, http_options=options)
        except (ImportError, OSError, RuntimeError, ValueError):
            return GeminiResult("unavailable")

        call_id = uuid4()
        started = perf_counter()
        self._requests_used += 1
        try:
            with client:
                response = client.models.generate_content(model=self._model, contents=prompt, config=config)
        except errors.APIError as error:
            self._quota_exhausted = error.code == 429 or error.status in {
                "RESOURCE_EXHAUSTED", "RATE_LIMIT_EXCEEDED",
            }
            return GeminiResult(
                "quota_exhausted" if self._quota_exhausted else "provider_error",
                provider_status=error.code,
                usage=Usage(call_id=call_id, provider="gemini", model=self._model, category=category,
                            count_source="unknown", duration_ms=int((perf_counter() - started) * 1000)),
            )
        except (httpx2.RequestError, OSError, RuntimeError, ValueError):
            return GeminiResult(
                "provider_error",
                usage=Usage(call_id=call_id, provider="gemini", model=self._model, category=category,
                            count_source="unknown", duration_ms=int((perf_counter() - started) * 1000)),
            )

        metadata = response.usage_metadata
        input_tokens = _known_count(metadata.prompt_token_count) if metadata else None
        output_tokens = _known_count(metadata.candidates_token_count) if metadata else None
        cached_tokens = _known_count(metadata.cached_content_token_count) if metadata else None
        if cached_tokens is not None and (input_tokens is None or cached_tokens > input_tokens):
            cached_tokens = None
        usage = Usage(
            call_id=call_id,
            provider="gemini",
            model=self._model,
            category=category,
            count_source="provider" if input_tokens is not None or output_tokens is not None else "unknown",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_input_tokens=cached_tokens,
            duration_ms=int((perf_counter() - started) * 1000),
        )
        finish_reason = response.candidates[0].finish_reason if response.candidates else None
        proposal = response.text if finish_reason == "STOP" else None
        return GeminiResult(
            "completed" if proposal and proposal.strip() else "incomplete",
            text=proposal,
            usage=usage,
            finish_reason=finish_reason,
            model_version=response.model_version,
            thought_tokens=_known_count(metadata.thoughts_token_count) if metadata else None,
            total_tokens=_known_count(metadata.total_token_count) if metadata else None,
        )
