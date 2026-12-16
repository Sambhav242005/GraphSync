"""Allowlisted read-only GraphSync tools and their JSON schemas/validators."""

from copy import deepcopy
import json
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, TypeAdapter, ValidationError
from pydantic import JsonValue

from app.contracts.domain import Contract

Query = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
Limit = Annotated[int, Field(ge=1, le=25, strict=True)]
Depth = Annotated[int, Field(ge=1, le=3, strict=True)]
Direction = Literal["incoming", "outgoing"]

_MAX_ARGUMENT_CHARS = 16_000


class LookupSymbolArgs(Contract):
    query: Query
    limit: Limit = 12


class SymbolReferencesArgs(Contract):
    node_id: str
    direction: Direction = "incoming"
    limit: Limit = 12


class TraceRelationshipsArgs(Contract):
    node_id: str
    direction: Direction = "incoming"
    depth: Depth = 2
    limit: Limit = 12


class ReadSourceArgs(Contract):
    evidence_id: str


class AskKnowledgeArgs(Contract):
    question: Question


_UUID = Annotated[str, Field(pattern=r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")]
_UUID_ADAPTER = TypeAdapter(_UUID)
# UUID-shaped strings are validated explicitly so the tool schemas stay small.
_VALIDATORS = {
    "lookup_symbol": TypeAdapter(LookupSymbolArgs),
    "symbol_references": TypeAdapter(SymbolReferencesArgs),
    "trace_relationships": TypeAdapter(TraceRelationshipsArgs),
    "read_source": TypeAdapter(ReadSourceArgs),
    "ask_knowledge": TypeAdapter(AskKnowledgeArgs),
}

_DESCRIPTIONS = {
    "lookup_symbol": "Search file names, definitions, routes and tests in the bound graph.",
    "symbol_references": "Return direct incoming or outgoing relationships with source evidence.",
    "trace_relationships": "Trace bounded directed relationships with evidence for every step.",
    "read_source": "Read the bounded committed excerpt identified by graph evidence.",
    "ask_knowledge": "Answer a question from cited evidence at the bound committed revision.",
}

TOOL_SCHEMAS: dict[str, dict] = {
    "lookup_symbol": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "query": {"type": "string", "minLength": 1, "maxLength": 120},
            "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 12},
        },
        "required": ["query"],
    },
    "symbol_references": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "node_id": {"type": "string", "format": "uuid"},
            "direction": {"type": "string", "enum": ["incoming", "outgoing"], "default": "incoming"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 12},
        },
        "required": ["node_id"],
    },
    "trace_relationships": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "node_id": {"type": "string", "format": "uuid"},
            "direction": {"type": "string", "enum": ["incoming", "outgoing"], "default": "incoming"},
            "depth": {"type": "integer", "minimum": 1, "maximum": 3, "default": 2},
            "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 12},
        },
        "required": ["node_id"],
    },
    "read_source": {
        "type": "object", "additionalProperties": False,
        "properties": {"evidence_id": {"type": "string", "format": "uuid"}},
        "required": ["evidence_id"],
    },
    "ask_knowledge": {
        "type": "object", "additionalProperties": False,
        "properties": {"question": {"type": "string", "minLength": 1, "maxLength": 512}},
        "required": ["question"],
    },
}

TOOL_NAMES = tuple(TOOL_SCHEMAS)


def tool_definitions() -> tuple[dict, ...]:
    """Fresh copies for every request; the provider cannot mutate the catalog."""
    return tuple(
        {"type": "function", "function": {
            "name": name, "description": _DESCRIPTIONS[name], "parameters": deepcopy(TOOL_SCHEMAS[name]),
        }}
        for name in TOOL_NAMES
    )


def validate_arguments(name: str, raw: str) -> tuple[dict[str, JsonValue], str | None]:
    """Return (arguments, reason). Unknown names and malformed args are denied."""
    if name not in _VALIDATORS:
        return {}, "unknown_tool"
    if not isinstance(raw, str) or len(raw) > _MAX_ARGUMENT_CHARS:
        return {}, "invalid_arguments"
    try:
        value = json.loads(raw)
        if not isinstance(value, dict):
            return {}, "invalid_arguments"
        validated = _VALIDATORS[name].validate_python(value)
    except (ValueError, TypeError, RecursionError, ValidationError):
        return {}, "invalid_arguments"
    arguments = validated.model_dump(mode="json")
    for key in ("node_id", "evidence_id"):
        if key in arguments:
            try:
                _UUID_ADAPTER.validate_python(arguments[key])
            except ValidationError:
                return {}, "invalid_arguments"
    return arguments, None
