"""Bounded candidate selection and deterministic routing fallback."""

import re
from time import perf_counter

from pydantic_core import PydanticSerializationError

from ..contracts.ports import DecisionModel, DecisionRequest, DecisionResult
from ..integrations.health import Probe

FALLBACK_VERSION = "deterministic-1"
_ID_TOKEN = re.compile(r"\w+(?:[.:-]\w+)*")
_REASON_CODE = re.compile(r"[a-z][a-z0-9_.-]{0,63}")
_MODEL_VERSION = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/+-]{0,127}")


def _elapsed_ms(started: float) -> int:
    return int((perf_counter() - started) * 1000)


class DecisionSelector:
    """Select only from caller-prefiltered IDs. Consumers enforce authorization."""

    def __init__(self, provider: DecisionModel | None = None) -> None:
        self._provider = provider
        self._provider_health = (
            Probe("decision-provider", "configured", "No provider result has been observed.")
            if provider is not None
            else Probe("decision-provider", "unavailable", "No model provider is configured.")
        )

    def health(self) -> tuple[Probe, Probe]:
        """Return local health and the last observed provider state without a model call."""
        return (
            Probe("decision-fallback", "available", "Deterministic ID matching is available.", FALLBACK_VERSION),
            self._provider_health,
        )

    def select(self, request: DecisionRequest) -> DecisionResult:
        started = perf_counter()
        if any(
            not candidate.strip() or len(candidate) > 100 for candidate in request.candidate_ids
        ) or len({candidate.casefold() for candidate in request.candidate_ids}) != len(request.candidate_ids):
            return DecisionResult(
                selected_ids=(), reason_code="invalid_candidates", mode="abstained",
                duration_ms=_elapsed_ms(started),
            )
        if not self._fits_input_limit(request):
            return DecisionResult(
                selected_ids=(), reason_code="input_limit", mode="abstained",
                duration_ms=_elapsed_ms(started),
            )
        if self._provider is None:
            return self._fallback(request, "provider_unconfigured", started)
        if request.limits.max_requests == 0:
            return self._fallback(request, "provider_budget_exhausted", started)

        try:
            # A configured provider owns its transport controls. This wrapper calls it once per request.
            result = self._provider.select(request)
        except Exception:
            self._provider_health = Probe("decision-provider", "unavailable", "The provider call failed.")
            return self._fallback(request, "provider_error", started)
        if not self._valid_result(result, request, set(request.candidate_ids)):
            self._provider_health = Probe("decision-provider", "unavailable", "The provider returned an invalid result.")
            return self._fallback(request, "provider_invalid", started)

        self._provider_health = Probe(
            "decision-provider", "available", "An allowlisted result was observed.", result.model_version,
        )
        return DecisionResult(
            selected_ids=result.selected_ids, reason_code=result.reason_code, mode=result.mode,
            model_version=result.model_version, duration_ms=_elapsed_ms(started),
        )

    @staticmethod
    def _fits_input_limit(request: DecisionRequest) -> bool:
        limit = request.limits.max_input_bytes
        content_length = len(request.purpose) + len(request.context) + sum(map(len, request.candidate_ids))
        if content_length > limit:
            return False
        try:
            return len(request.model_dump_json().encode("utf-8")) <= limit
        except (PydanticSerializationError, UnicodeEncodeError):
            return False

    @staticmethod
    def _valid_result(result: object, request: DecisionRequest, candidates: set[str]) -> bool:
        if not isinstance(result, DecisionResult):
            return False
        selected = getattr(result, "selected_ids", None)
        reason = getattr(result, "reason_code", None)
        version = getattr(result, "model_version", None)
        return (
            isinstance(selected, tuple)
            and len(selected) <= request.max_selected
            and all(isinstance(candidate, str) and candidate in candidates for candidate in selected)
            and len(set(selected)) == len(selected)
            and getattr(result, "mode", None) == ("model" if selected else "abstained")
            and isinstance(reason, str)
            and _REASON_CODE.fullmatch(reason) is not None
            and isinstance(version, str)
            and _MODEL_VERSION.fullmatch(version) is not None
        )

    @staticmethod
    def _fallback(request: DecisionRequest, reason: str, started: float) -> DecisionResult:
        mentioned = set(_ID_TOKEN.findall(request.purpose.casefold()))
        mentioned.update(_ID_TOKEN.findall(request.context.casefold()))
        selected = tuple(candidate for candidate in request.candidate_ids if candidate.casefold() in mentioned)
        return DecisionResult(
            selected_ids=selected[:request.max_selected], reason_code=reason,
            mode="fallback" if selected else "abstained", model_version=FALLBACK_VERSION,
            duration_ms=_elapsed_ms(started),
        )
