"""Opt-in Cloudflare Workers AI System 1 decision routing.

This adapter is the only component that holds the Cloudflare account/token. It sends
compact, caller-provided, opaque IDs and bounded public metadata; it never sees or
sends repository source, skill bodies or secrets. No retry, redirect or proxy is used.
"""

from dataclasses import dataclass
import json
import os
import re
from time import perf_counter
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from ..contracts.ports import DecisionModel, DecisionRequest, DecisionResult, ModelLimits
from .health import Probe

CLEF_MODEL_ID = "@cf/cloudflare/clef-flash"
CLEF_PAYLOAD_MODEL = "clef-flash"
JEV_MODEL_ID = "typesafe/jev-1.14.0"
API_ROOT = "https://api.cloudflare.com/client/v4/accounts"
# https://developers.cloudflare.com/workers-ai/models/clef-flash/
# https://developers.cloudflare.com/ai/models/typesafe/jev-1.14.0/
QUESTION = "select_skill"
ABSTAIN_ID = "no_match"
INSTRUCTIONS = "Choose the most useful allowed skill; choose the no-match sentinel when inappropriate."
NO_MATCH_LABEL = "No matching skill"
MAX_RESPONSE_BYTES = 16_384
DEADLINE_SECONDS = 5.0
_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,100}$")
_ACCOUNT = re.compile(r"^[a-f0-9]{32}$")
UsageCounts = dict[str, int | float]

Transport = Callable[[str, dict[str, Any], dict[str, str], float], dict[str, Any]]


class CloudflareError(ValueError):
    """A transport or response failure. Messages never contain credentials or source."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        raise HTTPError(req.full_url, code, "Redirect refused", headers, fp)


def _post(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float) -> dict[str, Any]:
    """One bounded HTTPS POST through a no-proxy, no-redirect opener."""
    body = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("utf-8")
    request = Request(url, data=body, headers=headers, method="POST")
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            if response.geturl() != url:
                raise CloudflareError("provider_redirect_refused")
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except HTTPError:
        raise CloudflareError("provider_http_error") from None
    except (URLError, TimeoutError, OSError, ValueError):
        raise CloudflareError("provider_transport_error") from None
    if len(raw) > MAX_RESPONSE_BYTES:
        raise CloudflareError("provider_response_too_large")
    try:
        data = json.loads(raw)
    except (UnicodeDecodeError, ValueError):
        raise CloudflareError("provider_invalid_response") from None
    if not isinstance(data, dict):
        raise CloudflareError("provider_invalid_response")
    return data


def _configuration() -> tuple[str, str, str]:
    return (
        os.getenv("GRAPHSYNC_CLOUDFLARE_ACCOUNT_ID", "").strip(),
        os.getenv("GRAPHSYNC_CLOUDFLARE_API_TOKEN", "").strip(),
        os.getenv("GRAPHSYNC_CLOUDFLARE_DECISION_MODEL", "").strip().casefold(),
    )


def _model_for(value: str) -> tuple[str, str, str]:
    """Return (model ID, REST suffix, reported version) for the pinned model set."""
    if value in {"", "clef", "clef-flash", CLEF_MODEL_ID.casefold()}:
        return CLEF_MODEL_ID, f"/{CLEF_MODEL_ID}", CLEF_PAYLOAD_MODEL
    if value in {"jev", JEV_MODEL_ID.casefold()}:
        return JEV_MODEL_ID, "", JEV_MODEL_ID
    raise CloudflareError("unsupported_model")


def probe_cloudflare() -> Probe:
    """Report configuration without making a provider call."""
    if os.getenv("GRAPHSYNC_ENABLE_CLOUDFLARE_DECISIONS") != "1":
        return Probe("cloudflare-decision", "unavailable", "System 1 routing is opt-in and disabled.")
    account, token, model = _configuration()
    if not _ACCOUNT.fullmatch(account) or not token:
        return Probe(
            "cloudflare-decision", "unavailable",
            "Set a server-side Cloudflare account ID and API token to enable System 1 routing.",
        )
    try:
        model_id, _, version = _model_for(model)
    except CloudflareError:
        return Probe("cloudflare-decision", "unavailable", "The configured Cloudflare model ID is unsupported.")
    return Probe("cloudflare-decision", "configured", "Credentials are present; no provider call has been made.", version)


@dataclass(frozen=True)
class CloudflareExchange:
    selected_ids: tuple[str, ...]
    confidence: float | None
    usage: UsageCounts


class CloudflareDecisionModel:
    """A DecisionModel backed by one Cloudflare Workers AI run per selection."""

    def __init__(
        self, account_id: str, token: str, limits: ModelLimits, *,
        model: str = "", transport: Transport = _post, deadline_seconds: float = DEADLINE_SECONDS,
    ) -> None:
        if not _ACCOUNT.fullmatch(account_id) or not token.strip():
            raise ValueError("A Cloudflare account ID and API token are required")
        if not 0 < deadline_seconds <= DEADLINE_SECONDS:
            raise ValueError("The decision deadline must be short and positive")
        self._model_id, suffix, self._version = _model_for(model)
        self._url = f"{API_ROOT}/{account_id}/ai/run{suffix}"
        self._token = token.strip()
        self._limits = limits
        self._transport = transport
        self._deadline = deadline_seconds
        self._requests = 0
        self.last_confidence: float | None = None
        self.last_usage: UsageCounts = {}

    @classmethod
    def from_environment(
        cls, limits: ModelLimits, *, transport: Transport = _post,
    ) -> "CloudflareDecisionModel | None":
        if os.getenv("GRAPHSYNC_ENABLE_CLOUDFLARE_DECISIONS") != "1":
            return None
        account, token, model = _configuration()
        if not _ACCOUNT.fullmatch(account) or not token:
            return None
        try:
            return cls(account, token, limits, model=model, transport=transport)
        except (CloudflareError, ValueError):
            return None

    @property
    def model_version(self) -> str:
        return self._version

    @property
    def request_count(self) -> int:
        return self._requests

    @property
    def probe(self) -> Probe:
        return Probe(
            "cloudflare-decision", "configured",
            f"{self._requests} Cloudflare decision request(s) observed this turn.", self._version,
        )

    def select(self, request: DecisionRequest) -> DecisionResult:
        started = perf_counter()
        if self._requests >= self._limits.max_requests:
            raise CloudflareError("provider_budget_exhausted")
        candidates = tuple(request.candidate_ids)
        if any(not _ID.fullmatch(candidate) for candidate in candidates):
            raise CloudflareError("invalid_candidates")
        criteria = self._criteria(request, candidates)
        criteria[ABSTAIN_ID] = NO_MATCH_LABEL
        state = self._state(request, criteria)
        payload = self._payload(request, state, criteria)
        try:
            encoded = len(json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("utf-8"))
        except (TypeError, ValueError):
            raise CloudflareError("invalid_input") from None
        if not encoded or encoded > self._limits.max_input_bytes:
            raise CloudflareError("input_limit")
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        self._requests += 1
        try:
            response = self._transport(self._url, payload, headers, self._deadline)
        except CloudflareError:
            raise
        except (OSError, RuntimeError, TypeError, ValueError):
            raise CloudflareError("provider_transport_error") from None
        exchange = self._parse(response, set(candidates), request.max_selected)
        self.last_confidence = exchange.confidence
        self.last_usage = exchange.usage
        return DecisionResult(
            selected_ids=exchange.selected_ids,
            reason_code="cloudflare_choice" if exchange.selected_ids else "cloudflare_abstained",
            mode="model" if exchange.selected_ids else "abstained",
            model_version=self._version,
            duration_ms=int((perf_counter() - started) * 1000),
        )

    @staticmethod
    def _criteria(request: DecisionRequest, candidates: tuple[str, ...]) -> dict[str, str]:
        meta: dict[str, Any] = {}
        try:
            parsed = json.loads(request.context)
            if isinstance(parsed, dict):
                meta = parsed
        except (TypeError, ValueError):
            meta = {}
        labels: dict[str, str] = {}
        for candidate in candidates:
            entry = meta.get(candidate) if isinstance(meta, dict) else None
            label = entry.get("label") if isinstance(entry, dict) else None
            labels[candidate] = str(label)[:80] if isinstance(label, str) and label.strip() else "candidate"
        return labels

    @staticmethod
    def _state(request: DecisionRequest, criteria: dict[str, str]) -> str:
        compact = {
            "purpose": request.purpose[:256],
            "candidates": [{"id": key, "label": value} for key, value in criteria.items()],
        }
        return json.dumps(compact, separators=(",", ":"), ensure_ascii=False)

    def _payload(self, request: DecisionRequest, state: str, criteria: dict[str, str]) -> dict[str, Any]:
        question = {
            "type": "choice",
            "instructions": INSTRUCTIONS,
            "criteria": criteria,
        }
        if self._model_id == JEV_MODEL_ID:
            return {
                "model": JEV_MODEL_ID,
                "input": {"state": state, "questions": {QUESTION: question}},
            }
        return {
            "model": CLEF_PAYLOAD_MODEL,
            "state": state,
            "questions": {QUESTION: question},
        }

    @staticmethod
    def _parse(response: dict[str, Any], allowed: set[str], max_selected: int) -> CloudflareExchange:
        """Accept only the documented nested choice envelope and its own allowlist."""
        if response.get("success") is not True or not isinstance(response.get("result"), dict):
            raise CloudflareError("provider_invalid_response")
        result = response["result"]
        answers = result.get("answers")
        if not isinstance(answers, dict):
            raise CloudflareError("provider_invalid_response")
        question = answers.get(QUESTION)
        if not isinstance(question, dict) or question.get("type") != "choice":
            raise CloudflareError("provider_invalid_response")
        choice = question.get("choice")
        if not isinstance(choice, str):
            raise CloudflareError("provider_invalid_response")
        permitted = allowed | {ABSTAIN_ID}
        probabilities = question.get("probabilities")
        if probabilities is not None:
            if not isinstance(probabilities, dict) or any(
                not isinstance(key, str) or key not in permitted
                or type(amount) not in {int, float} or not 0 <= amount <= 1
                for key, amount in probabilities.items()
            ):
                raise CloudflareError("provider_unknown_id")
        confidence: float | None = None
        value = question.get("confidence")
        if type(value) in {int, float} and 0 <= value <= 1:
            confidence = float(value)
        usage: UsageCounts = {}
        source = result.get("usage")
        if isinstance(source, dict):
            for key in ("input_tokens", "output_tokens", "total_tokens", "cached_tokens",
                        "prompt_tokens", "completion_tokens"):
                amount = source.get(key)
                if type(amount) in {int, float} and 0 <= amount <= 1_000_000:
                    usage[key] = amount
        if choice == ABSTAIN_ID:
            selected: tuple[str, ...] = ()
        elif choice in allowed:
            selected = (choice,)
        else:
            raise CloudflareError("provider_unknown_id")
        if len(selected) > max_selected:
            raise CloudflareError("provider_too_many_ids")
        return CloudflareExchange(selected, confidence, usage)


def cloudflare_provider(limits: ModelLimits) -> DecisionModel | None:
    """Factory used by the skill service; injectable so tests never contact Cloudflare."""
    return CloudflareDecisionModel.from_environment(limits)
