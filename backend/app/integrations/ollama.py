"""Bounded local-only Ollama adapters for decision and schema-constrained generation."""

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
import json
import os
import re
from time import perf_counter
from typing import Any, Literal, Protocol

from app.cognition.redaction import redact_excerpt
from app.contracts.domain import Contract, UtcTimestamp
from app.contracts.ports import DecisionRequest, DecisionResult

_DECIDER = "d1-omni:latest"
_EXTRACTOR = "hf.co/Xylolabs/clairic-flash-GGUF:Q4_K_M"
_TAG = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,126}")
_MAX_BYTES = 128 * 1024


class ModelUnavailable(RuntimeError):
    """A safe local model call could not be completed."""


class LocalModel(Contract):
    role: Literal["decision", "extraction", "synthesis"]
    tag: str
    digest: str | None
    size: str | None
    health: Literal["ready", "offline", "missing", "unsupported"]
    last_probe: UtcTimestamp


class LocalModels(Contract):
    models: tuple[LocalModel, ...]


@dataclass(frozen=True)
class ModelReply:
    value: dict[str, Any]
    model: str
    duration_ms: int
    input_tokens: int | None
    output_tokens: int | None


class KnowledgeModelProvider(Protocol):
    decision_tag: str
    chat_tag: str

    def choice(self, question: str, criteria: dict[str, str]) -> ModelReply: ...
    def structured(self, instructions: str, data: dict, schema: dict, *, max_tokens: int = 384) -> ModelReply: ...


def _transport(method: str, path: str, payload: dict | None, timeout: int) -> dict:
    if os.getenv("GRAPHSYNC_HOSTED") == "1":
        raise ModelUnavailable("Local models are disabled on the hosted server")
    try:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        if body is not None and len(body) > _MAX_BYTES:
            raise ModelUnavailable("Model input exceeded its byte budget")
        with closing(HTTPConnection("127.0.0.1", 11434, timeout=timeout)) as connection:
            connection.request(method, path, body=body, headers={"Content-Type": "application/json"})
            with connection.getresponse() as response:
                if response.status != 200:
                    raise ModelUnavailable("Local model request failed")
                raw = response.read(_MAX_BYTES + 1)
                if len(raw) > _MAX_BYTES:
                    raise ModelUnavailable("Model output exceeded its byte budget")
                value = json.loads(raw)
    except (HTTPException, OSError, ValueError, RecursionError) as error:
        raise ModelUnavailable("Local inference service unavailable") from error
    if not isinstance(value, dict):
        raise ModelUnavailable("Unexpected local inference response")
    return value


def _tag(variable: str, default: str) -> str:
    value = os.getenv(variable) or default
    if not _TAG.fullmatch(value) or "cloud" in value.casefold() or ".." in value:
        raise ModelUnavailable("Use an installed local model tag")
    return value


def _count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


class OllamaProvider:
    def __init__(self, *, transport: Callable = _transport) -> None:
        self._send = transport
        self.decision_tag = _tag("GRAPHSYNC_OLLAMA_DECISION_MODEL", _DECIDER)
        self.chat_tag = _tag("GRAPHSYNC_OLLAMA_EXTRACTION_MODEL", _EXTRACTOR)

    def _show(self, tag: str, capability: str) -> dict:
        response = self._send("POST", "/api/show", {"model": tag}, 3)
        if (response.get("remote_model") or response.get("remote_host")
                or capability not in response.get("capabilities", [])):
            raise ModelUnavailable("Installed model lacks the required local capability")
        return response

    def health(self) -> LocalModels:
        timestamp = datetime.now(timezone.utc)
        try:
            tags = self._send("GET", "/api/tags", None, 3).get("models", [])
            installed = {m.get("name"): m for m in tags if isinstance(m, dict)}
        except (ModelUnavailable, TypeError):
            installed = None
        rows = []
        for role, tag, capability in (("decision", self.decision_tag, "decision"),
                                      ("extraction", self.chat_tag, "completion")):
            entry = (installed or {}).get(tag, {})
            health = "offline" if installed is None else "missing"
            if entry:
                try:
                    self._show(tag, capability)
                    health = "ready"
                except ModelUnavailable:
                    health = "unsupported"
            details = entry.get("details") or {}
            rows.append(LocalModel(role=role, tag=tag, digest=entry.get("digest"), size=details.get("parameter_size"),
                                   health=health, last_probe=timestamp))
        rows.append(rows[-1].model_copy(update={"role": "synthesis"}))
        return LocalModels(models=tuple(rows))

    def choice(self, question: str, criteria: dict[str, str]) -> ModelReply:
        if not 2 <= len(criteria) <= 26:
            raise ModelUnavailable("Decision choices exceed the model limits")
        start = perf_counter()
        self._show(self.decision_tag, "decision")
        response = self._send("POST", "/v1/systemone", {
            "model": self.decision_tag, "state": redact_excerpt(question)[0], "questions": {
                "route": {"type": "choice", "instructions": "Choose the best permitted source for the request.",
                          "criteria": criteria},
            },
        }, 30)
        try:
            choice = response["answers"]["route"]["choice"]
            if choice not in criteria:
                raise ValueError
            usage = response.get("usage", {})
            return ModelReply({"choice": choice}, self.decision_tag, int((perf_counter() - start) * 1000),
                              _count(usage.get("input_tokens")), _count(usage.get("output_tokens")))
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise ModelUnavailable("Invalid model decision") from error

    def structured(self, instructions: str, data: dict, schema: dict, *, max_tokens: int = 384) -> ModelReply:
        start = perf_counter()
        if not 1 <= max_tokens <= 1024:
            raise ModelUnavailable("Output token budget exceeded")
        self._show(self.chat_tag, "completion")
        response = self._send("POST", "/api/chat", {
            "model": self.chat_tag, "stream": False, "think": False, "format": schema,
            "options": {"temperature": 0, "num_predict": max_tokens},
            "messages": [{"role": "system", "content": instructions},
                         {"role": "user", "content": json.dumps(data, ensure_ascii=False)}],
        }, 60)
        try:
            if not response.get("done") or response.get("done_reason") == "length":
                raise ValueError
            value = json.loads(response["message"]["content"])
            if not isinstance(value, dict):
                raise ValueError
        except (KeyError, ValueError, TypeError, RecursionError) as error:
            raise ModelUnavailable("Invalid structured model output") from error
        return ModelReply(value, self.chat_tag, int((perf_counter() - start) * 1000),
                          _count(response.get("prompt_eval_count")), _count(response.get("eval_count")))


class OllamaDecisionModel:
    """Rank prefiltered candidate IDs with human-readable choice labels."""

    def __init__(self, provider: OllamaProvider | None = None) -> None:
        self.provider = provider or OllamaProvider()
        self.last_reply: ModelReply | None = None

    def select(self, request: DecisionRequest) -> DecisionResult:
        if request.limits.max_requests < 1 or not 1 <= len(request.candidate_ids) <= 25:
            raise ModelUnavailable("Decision request exceeds its budget")
        try:
            metadata = json.loads(request.context)
        except ValueError:
            metadata = {}
        criteria = {}
        for key in request.candidate_ids:
            item = metadata.get(key) if isinstance(metadata, dict) else None
            label = item.get("label") if isinstance(item, dict) else key
            criteria[key] = redact_excerpt(str(label or key))[0][:160]
        if "abstain" in criteria:
            raise ModelUnavailable("Reserved candidate ID")
        criteria["abstain"] = "No relevant choice"
        reply = self.provider.choice(request.purpose, criteria)
        self.last_reply = reply
        choice = reply.value["choice"]
        return DecisionResult(selected_ids=() if choice == "abstain" else (choice,),
                              reason_code="no_match" if choice == "abstain" else "local_choice",
                              mode="abstained" if choice == "abstain" else "model", model_version=reply.model,
                              duration_ms=reply.duration_ms)
