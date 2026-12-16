"""Bounded OpenAI-compatible Chat Completions adapter (stdlib http.client only).

This module never logs or returns the operator key. Provider error details are
fixed codes, never the remote response body, which could echo credentials.
"""

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPSConnection, HTTPException
import ipaddress
import json
import os
from typing import Any, NamedTuple
from urllib.parse import urlsplit
from time import perf_counter

from pydantic import SecretStr

_TIMEOUT = 45
_PROBE_TIMEOUT = 30
_MAX_REQUEST_BYTES = 256 * 1024
_MAX_RESPONSE_BYTES = 512 * 1024
_MAX_CONTENT_CHARS = 32_000
_MAX_ARGUMENT_CHARS = 16_000
_MAX_TOOL_CALLS = 8
_ALLOW_NONLOOPBACK_ENV = "GRAPHSYNC_HOSTED_ALLOW_NONLOOPBACK"
_SAFE_CODES = frozenset({
    "provider_unavailable", "provider_rejected", "invalid_response", "response_too_large",
    "request_too_large", "request_invalid", "provider_origin_invalid",
    "provider_model_invalid", "provider_timeout_invalid",
})

Transport = Callable[[str, str, dict[str, Any], int], dict[str, Any]]


class ProviderError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ProviderUnavailable(ProviderError):
    """A provider call could not be completed within its bounds."""


class ConnectionTarget(NamedTuple):
    host: str
    port: int
    tls: bool


def validate_base_url(base_url: str, *, allow_nonloopback: bool = False) -> ConnectionTarget:
    """Accept an origin only: loopback http for local dev, opt-in https elsewhere."""
    try:
        parts = urlsplit(base_url)
        if (parts.scheme not in ("http", "https") or not parts.hostname
                or parts.username is not None or parts.password is not None
                or parts.path not in ("", "/") or parts.query or parts.fragment):
            raise ValueError
        host = parts.hostname.lower()
        port = parts.port or (443 if parts.scheme == "https" else 80)
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = host == "localhost" or host.endswith(".localhost")
        if not loopback and not allow_nonloopback:
            raise ValueError
        if not loopback and parts.scheme != "https":
            raise ValueError
        return ConnectionTarget(host, port, parts.scheme == "https")
    except ValueError as error:
        raise ProviderUnavailable("provider_origin_invalid") from error


def operator_allows_nonloopback() -> bool:
    """Explicit operator opt-in from the server environment, never from the browser."""
    return os.getenv(_ALLOW_NONLOOPBACK_ENV) == "1"


@dataclass(frozen=True)
class ToolCallRequest:
    id: str
    name: str
    raw_arguments: str


@dataclass(frozen=True)
class CompletionReply:
    content: str
    tool_calls: tuple[ToolCallRequest, ...]
    input_tokens: int | None
    output_tokens: int | None
    model: str
    finish_reason: str | None


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    detail: str
    latency_ms: int


def _count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _bounded_text(value: object, limit: int) -> str | None:
    return value if isinstance(value, str) and len(value) <= limit else None


class OpenAICompatibleProvider:
    """POST {base_url}/chat/completions with capped bodies, responses and timeouts."""

    def __init__(
        self, *, base_url: str, model: str, api_key: SecretStr,
        transport: Transport | None = None, timeout: int = _TIMEOUT,
        allow_nonloopback: bool = False,
    ) -> None:
        self._target = validate_base_url(base_url, allow_nonloopback=allow_nonloopback)
        if not isinstance(model, str) or not 1 <= len(model) <= 128:
            raise ProviderUnavailable("provider_model_invalid")
        if not isinstance(timeout, int) or not 30 <= timeout <= 60:
            raise ProviderUnavailable("provider_timeout_invalid")
        self.model = model
        self._key = api_key if isinstance(api_key, SecretStr) else SecretStr(str(api_key))
        self._timeout = timeout
        self._transport = transport

    def _http(self, method: str, path: str, payload: dict[str, Any], timeout: int) -> dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if len(body) > _MAX_REQUEST_BYTES:
            raise ProviderUnavailable("request_too_large")
        connection_type = HTTPSConnection if self._target.tls else HTTPConnection
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._key.get_secret_value()}",
            "Accept": "application/json",
        }
        try:
            with closing(connection_type(self._target.host, self._target.port, timeout=timeout)) as connection:
                connection.request(method, path, body=body, headers=headers)
                # http.client never follows redirects; reject any non-200 response.
                with connection.getresponse() as response:
                    if response.status != 200:
                        raise ProviderUnavailable("provider_rejected")
                    raw = response.read(_MAX_RESPONSE_BYTES + 1)
            if len(raw) > _MAX_RESPONSE_BYTES:
                raise ProviderUnavailable("response_too_large")
            value = json.loads(raw)
        except (HTTPException, OSError, ValueError, RecursionError) as error:
            if isinstance(error, ProviderUnavailable):
                raise
            raise ProviderUnavailable("provider_unavailable") from error
        if not isinstance(value, dict):
            raise ProviderUnavailable("invalid_response")
        return value

    def _send(self, payload: dict[str, Any], *, timeout: int) -> dict[str, Any]:
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError, RecursionError) as error:
            raise ProviderUnavailable("request_invalid") from error
        if len(body) > _MAX_REQUEST_BYTES:
            raise ProviderUnavailable("request_too_large")
        value = (self._transport or self._http)("POST", "/chat/completions", payload, timeout)
        if not isinstance(value, dict):
            raise ProviderUnavailable("invalid_response")
        if len(json.dumps(value, ensure_ascii=False).encode("utf-8")) > _MAX_RESPONSE_BYTES:
            raise ProviderUnavailable("response_too_large")
        return value

    def complete(
        self, messages: tuple[dict[str, Any], ...], tools: tuple[dict[str, Any], ...] | None,
        *, max_tokens: int,
    ) -> CompletionReply:
        if type(max_tokens) is not int or not 1 <= max_tokens <= 2048:
            raise ProviderUnavailable("request_invalid")
        payload: dict[str, Any] = {
            "model": self.model, "messages": list(messages),
            "temperature": 0, "stream": False, "max_tokens": max_tokens,
        }
        if tools:
            payload["tools"] = list(tools)
            payload["tool_choice"] = "auto"
        value = self._send(payload, timeout=self._timeout)
        try:
            choice = value["choices"][0]
            message = choice["message"]
            if not isinstance(message, dict):
                raise ValueError
            content = _bounded_text(message.get("content"), _MAX_CONTENT_CHARS)
            if content is None and message.get("content") is not None:
                raise ValueError
            raw_calls = message.get("tool_calls") or []
            if not isinstance(raw_calls, list) or len(raw_calls) > _MAX_TOOL_CALLS:
                raise ValueError
            calls = []
            for position, item in enumerate(raw_calls):
                function = item["function"]
                name = _bounded_text(function["name"], 128)
                arguments = _bounded_text(function["arguments"], _MAX_ARGUMENT_CHARS)
                identifier = _bounded_text(item.get("id"), 128) or f"call-{position}"
                if not name or arguments is None:
                    raise ValueError
                calls.append(ToolCallRequest(identifier, name, arguments))
            usage = value.get("usage") or {}
            model = _bounded_text(value.get("model"), 128) or self.model
            finish = _bounded_text(choice.get("finish_reason"), 32)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
            raise ProviderUnavailable("invalid_response") from error
        return CompletionReply(
            content=content or "", tool_calls=tuple(calls),
            input_tokens=_count(usage.get("prompt_tokens")),
            output_tokens=_count(usage.get("completion_tokens")),
            model=model, finish_reason=finish,
        )

    def probe(self) -> ProbeResult:
        start = perf_counter()
        try:
            self._send({
                "model": self.model,
                "messages": [{"role": "user", "content": "Reply with OK."}],
                "temperature": 0, "stream": False, "max_tokens": 1,
            }, timeout=_PROBE_TIMEOUT)
        except ProviderError as error:
            # Transport errors are untrusted: only fixed codes are ever exposed.
            detail = error.code if error.code in _SAFE_CODES else "provider_unavailable"
            return ProbeResult(False, detail, int((perf_counter() - start) * 1000))
        except Exception:
            return ProbeResult(False, "provider_unavailable", int((perf_counter() - start) * 1000))
        return ProbeResult(True, "ok", int((perf_counter() - start) * 1000))
