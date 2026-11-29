"""Extract typed source-backed candidates using an allowlist and exact spans."""

from hashlib import sha256
import json
import math
import re
from typing import Literal

from ..contracts.domain import Contract
from ..contracts.ports import ExtractionModel, ExtractionRequest, FactCandidate
from .redaction import ASSIGNMENT, FIELD_NAME, QUOTED_VALUE, redact_excerpt, sensitive_field

EXTRACTOR_VERSION = "deterministic-extraction-1"
MAX_EXCERPT_BYTES = 65_536
MAX_CANDIDATES = 32
MAX_VALUE_BYTES = 512
_FIELD = re.compile(ASSIGNMENT + rf"""(?P<value>{QUOTED_VALUE}|[^\s,;{{}}\[\]"']+)""")
_PREDICATE = re.compile(FIELD_NAME)
_VERSION = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/+-]{0,127}")


class ExtractionOutcome(Contract):
    candidates: tuple[FactCandidate, ...] = ()
    mode: Literal["model", "fallback", "abstained"]
    reason_code: str
    extractor_version: str = EXTRACTOR_VERSION


def _scalar(source: str) -> str | int | float | bool | None:
    if source.startswith("'") and source.endswith("'"):
        return source[1:-1]
    try:
        value = json.loads(source)
    except (ValueError, RecursionError):
        return source
    if type(value) is str:
        try:
            value.encode("utf-8")
        except UnicodeError:
            return source
    if value is None or type(value) in (str, int, bool) or type(value) is float and math.isfinite(value):
        return value
    return source


def _contains_secret(start: int, end: int, masks: tuple[tuple[int, int], ...]) -> bool:
    return any(start < mask_end and end > mask_start for mask_start, mask_end in masks)


def validate_predicates(predicates: tuple[str, ...]) -> None:
    if len(predicates) > 64 or any(_PREDICATE.fullmatch(predicate) is None for predicate in predicates):
        raise ValueError("Extraction requires a bounded predicate allowlist")


class EvidenceExtractor:
    """A safe default with one call at most to an explicitly configured adapter."""

    def __init__(self, provider: ExtractionModel | None = None, *, provider_version: str | None = None) -> None:
        if provider is not None and (provider_version is None or _VERSION.fullmatch(provider_version) is None):
            raise ValueError("An explicitly configured extraction provider requires a version")
        self._provider = provider
        self._provider_version = provider_version or EXTRACTOR_VERSION

    def extract(self, request: ExtractionRequest) -> tuple[FactCandidate, ...]:
        return self.review(request).candidates

    def review(self, request: ExtractionRequest) -> ExtractionOutcome:
        snapshot, evidence, excerpt = request.snapshot, request.evidence, request.excerpt
        if evidence.project_id != snapshot.project_id or evidence.snapshot_id != snapshot.id or snapshot.state == "unavailable":
            raise ValueError("Extraction evidence does not belong to the available snapshot")
        validate_predicates(request.allowed_predicates)
        if len(excerpt) > MAX_EXCERPT_BYTES:
            return ExtractionOutcome(mode="abstained", reason_code="input_limit")
        try:
            encoded = excerpt.encode("utf-8")
        except UnicodeError:
            raise ValueError("Extraction evidence must be valid UTF-8") from None
        if sha256(encoded).hexdigest() != evidence.content_hash:
            raise ValueError("The extraction excerpt does not match its evidence hash")
        if len(encoded) > min(MAX_EXCERPT_BYTES, request.limits.max_input_bytes):
            return ExtractionOutcome(mode="abstained", reason_code="input_limit")
        allowed = {
            predicate for predicate in request.allowed_predicates
            if not sensitive_field(predicate) and not redact_excerpt(predicate)[1]
        }
        if not allowed:
            return ExtractionOutcome(mode="abstained", reason_code="no_allowed_predicates")

        visible, masks = redact_excerpt(excerpt)
        local = self._structured(request, visible, allowed, masks)
        if local:
            return ExtractionOutcome(candidates=local, mode="fallback", reason_code="structured_fields")
        if self._provider is None:
            return ExtractionOutcome(mode="abstained", reason_code="provider_unconfigured")
        if request.limits.max_requests == 0:
            return ExtractionOutcome(mode="abstained", reason_code="provider_budget_exhausted")
        sanitized = request.model_copy(update={
            "excerpt": visible,
            "allowed_predicates": tuple(dict.fromkeys(predicate for predicate in request.allowed_predicates if predicate in allowed)),
            "limits": request.limits.model_copy(update={"max_requests": 1}),
        })
        if len(sanitized.model_dump_json().encode("utf-8")) > request.limits.max_input_bytes:
            return ExtractionOutcome(mode="abstained", reason_code="provider_input_limit")
        try:
            raw = self._provider.extract(sanitized)
        except Exception:
            return ExtractionOutcome(mode="abstained", reason_code="provider_error",
                                     extractor_version=self._provider_version)
        if not self._valid(raw, request, allowed, masks):
            return ExtractionOutcome(mode="abstained", reason_code="provider_invalid",
                                     extractor_version=self._provider_version)
        return ExtractionOutcome(
            candidates=raw, mode="model" if raw else "abstained",
            reason_code="provider_candidates" if raw else "provider_abstained", extractor_version=self._provider_version,
        )

    @staticmethod
    def _structured(
        request: ExtractionRequest, visible: str, allowed: set[str], masks: tuple[tuple[int, int], ...],
    ) -> tuple[FactCandidate, ...]:
        candidates = []
        for match in _FIELD.finditer(visible):
            predicate, raw = match["key"].strip("\"'"), match["value"]
            start, end = match.span("value")
            if predicate not in allowed or len(raw.encode("utf-8")) > MAX_VALUE_BYTES or _contains_secret(start, end, masks):
                continue
            candidates.append(FactCandidate(
                evidence_id=request.evidence.id, predicate=predicate, value=_scalar(raw),
                excerpt_start=start, excerpt_end=end,
            ))
            if len(candidates) == MAX_CANDIDATES:
                break
        return tuple(candidates)

    @staticmethod
    def _valid(
        raw: object, request: ExtractionRequest, allowed: set[str], masks: tuple[tuple[int, int], ...],
    ) -> bool:
        if not isinstance(raw, tuple) or len(raw) > MAX_CANDIDATES:
            return False
        seen = set()
        for item in raw:
            if not isinstance(item, FactCandidate) or getattr(item, "evidence_id", None) != request.evidence.id:
                return False
            predicate = getattr(item, "predicate", None)
            start, end = getattr(item, "excerpt_start", None), getattr(item, "excerpt_end", None)
            if type(predicate) is not str or predicate not in allowed or type(start) is not int or type(end) is not int:
                return False
            spot = (predicate, start, end)
            if not 0 <= start < end <= len(request.excerpt) or spot in seen or _contains_secret(start, end, masks):
                return False
            source = request.excerpt[start:end]
            if len(source.encode("utf-8")) > MAX_VALUE_BYTES or not hasattr(item, "value"):
                return False
            value = _scalar(source)
            if type(value) is not type(item.value) or value != item.value:
                return False
            seen.add(spot)
        return True
