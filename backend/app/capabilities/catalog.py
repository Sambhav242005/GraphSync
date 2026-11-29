"""Compact capability catalog built from metadata and digests only.

Skill text and MCP output are untrusted data. This module never executes or
forwards them: it keeps a bounded, redacted purpose, a deterministic input
schema hash, an effect class, a health state and the scopes that a capability
needs. Instructor text can change a hash or a health state; it cannot add a
scope, a grant or a new capability id.
"""

from collections.abc import Callable
from hashlib import sha256
import json
import re
from typing import Annotated, Literal

from pydantic import Field

from app.capabilities.skills import SkillEntry
from app.cognition.redaction import redact_excerpt
from app.contracts.domain import ContentHash, Contract
from app.contracts.ports import CapabilityId, CapabilityMeta

EffectClass = Literal["read", "write", "external", "advisory"]
CapabilityKind = Literal["native", "mcp", "skill"]
Health = Literal["available", "unavailable", "unconfigured", "review_required", "disabled"]
ScopeName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,40}(?::[a-z][a-z0-9_-]{0,40})?$")]
Purpose = Annotated[str, Field(min_length=1, max_length=200)]
_STOP = frozenset(
    "a an and are by can do does find for from how i in into is of on or show the to use used using with "
    "skill skills task tasks review inspect available capability capabilities change read write".split()
)
_TOKEN = re.compile(r"[a-z0-9]+")
_WHITESPACE = re.compile(r"\s+")


def _clean(value: str) -> str:
    """Keep a short, redacted, printable description; never keep instructions."""
    redacted, _ = redact_excerpt(str(value)[:1_024])
    return _WHITESPACE.sub(" ", "".join(char for char in redacted if char.isprintable())).strip()[:200] or "Capability"


def digest(payload: dict[str, object]) -> ContentHash:
    """Stable canonical digest; JSON only, no arbitrary object serialization."""
    return sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()


def _scope_hash(value: str) -> ContentHash:
    return sha256(value.encode("utf-8")).hexdigest()


class CatalogEntry(Contract):
    id: CapabilityId
    kind: CapabilityKind
    purpose: Purpose
    effect_class: EffectClass
    input_schema_hash: ContentHash
    version: Annotated[str, Field(min_length=1, max_length=40)]
    health: Health
    required_scopes: tuple[ScopeName, ...]
    source_hash: ContentHash | None = None

    def as_meta(self) -> CapabilityMeta:
        """Adapt to the existing gateway contract without changing shared types."""
        return CapabilityMeta(
            id=self.id, kind=self.kind, version=self.version, purpose=self.purpose,
            schema_hash=self.input_schema_hash, scopes=self.required_scopes,
            side_effect="read" if self.effect_class == "advisory" else self.effect_class,
        )


class _Descriptor(Contract):
    id: CapabilityId
    kind: CapabilityKind
    purpose: Purpose
    effect_class: EffectClass
    version: Annotated[str, Field(min_length=1, max_length=40)]
    health: Health
    required_scopes: tuple[ScopeName, ...]


_DESCRIPTORS: tuple[_Descriptor, ...] = (
    _Descriptor(
        id="read-source", kind="native", purpose="Read committed source inside an approved path scope",
        effect_class="read", version="1.0", health="available", required_scopes=("source:read",),
    ),
    _Descriptor(
        id="project-skills", kind="skill", purpose="Discover pinned project skill instructions for review",
        effect_class="advisory", version="1.0", health="available", required_scopes=(),
    ),
    _Descriptor(
        id="mcp-symbol-lookup", kind="mcp", purpose="Look up symbols in one pinned committed snapshot",
        effect_class="read", version="1.0", health="unavailable", required_scopes=("graph:read",),
    ),
    _Descriptor(
        id="cloudflare-ranking", kind="mcp", purpose="Advisory ranking of eligible skill revisions",
        effect_class="external", version="1.0", health="unconfigured", required_scopes=("model:advisory",),
    ),
)


def _entry(descriptor: _Descriptor, *, health: Health | None = None, source_hash: ContentHash | None = None) -> CatalogEntry:
    schema = digest({
        "id": descriptor.id, "kind": descriptor.kind, "version": descriptor.version,
        "effect_class": descriptor.effect_class, "required_scopes": list(descriptor.required_scopes),
    })
    return CatalogEntry(
        id=descriptor.id, kind=descriptor.kind, purpose=_clean(descriptor.purpose),
        effect_class=descriptor.effect_class, input_schema_hash=schema, version=descriptor.version,
        health=health or descriptor.health, required_scopes=descriptor.required_scopes, source_hash=source_hash,
    )


def skill_entry(skill: SkillEntry) -> CatalogEntry:
    """Describe a skill by hash and trusted selection state, not by its instructions."""
    purpose = _clean(skill.purpose)
    content = digest({
        "path": _scope_hash(skill.path), "name": _scope_hash(skill.name),
        "purpose": _scope_hash(purpose), "content_hash": skill.content_hash,
        "version": skill.version,
    })
    schema = digest({"id": skill.id, "kind": "skill", "content_hash": skill.content_hash, "version": skill.version})
    health: Health = "review_required" if skill.review_required else ("available" if skill.enabled else "disabled")
    return CatalogEntry(
        id=skill.id, kind="skill", purpose=purpose, effect_class="advisory", input_schema_hash=schema,
        version=skill.version, health=health, required_scopes=(), source_hash=skill.content_hash,
    )


def relevance(entry: CatalogEntry, task_summary: str) -> int:
    """Deterministic, metadata-only relevance used to form a minimum candidate set."""
    terms = {term for term in _TOKEN.findall(_clean(task_summary).casefold()) if term not in _STOP and len(term) > 2}
    words = {term for term in _TOKEN.findall(entry.purpose.casefold()) if term not in _STOP}
    return len(terms & words)


class Catalog:
    """Resolves a health-probed catalog; the probe may only change health."""

    def __init__(
        self, *, skills: tuple[SkillEntry, ...] = (),
        health_probe: Callable[[str], Health | None] | None = None,
    ) -> None:
        self._skills = skills
        self._health_probe = health_probe

    def entries(self, *, skills: tuple[SkillEntry, ...] | None = None) -> tuple[CatalogEntry, ...]:
        entries = []
        for descriptor in _DESCRIPTORS:
            probed = self._health_probe(descriptor.id) if self._health_probe else None
            if probed not in {"available", "unavailable", "unconfigured", "review_required", "disabled"}:
                probed = None
            entries.append(_entry(descriptor, health=probed))
        entries.extend(skill_entry(skill) for skill in (self._skills if skills is None else skills))
        return tuple(sorted(entries, key=lambda item: (item.kind, item.id)))

    def by_id(self, capability_id: str) -> CatalogEntry | None:
        return next((entry for entry in self.entries() if entry.id == capability_id), None)


DEFAULT_CATALOG = Catalog()
