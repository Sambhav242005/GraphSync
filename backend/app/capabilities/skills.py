"""Bounded discovery, review and advisory ranking of project skill instructions.

Skills are plain committed SKILL.md files at conventional project roots. Discovery
reads immutable Git objects only; instructions are never executed by GraphSync and
never expand tool authority. Ranking is advisory and opt-in, and does not issue grants.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Annotated, Callable, Literal
from uuid import UUID, uuid4

from pydantic import Field, StringConstraints

from app.capabilities.skill_sources import (
    MAX_ENTRIES, MAX_SKILL_BYTES, MAX_TREE_BYTES, SkillSourceView, SourceFile, SourceManifest,
    folder_roots, read_folder, read_github,
)
from app.cognition.decision import DecisionSelector
from app.cognition.redaction import redact_excerpt
from app.capabilities.policy import protect_path
from app.contracts.domain import (
    BranchRef, CommitSha, Contract, ContentHash, Nonnegative, Positive, Project, RepoPath, Snapshot, UtcTimestamp,
)
from app.contracts.ports import DecisionModel, DecisionRequest, ModelLimits
from app.db import Database, UnitOfWork, WriteConflict
from app.db.project_skills import SkillSelection
from app.ingestion.git_source import GitSource, GitSourceError, TreeEntry
from app.integrations.cloudflare import cloudflare_provider, probe_cloudflare
from app.projects.service import ProjectError, ProjectService

SKILL_ROOTS = (".claude/skills", ".codex/skills", ".agents/skills", ".opencode/skills", "skills")
MAX_DETAIL_BYTES = 8_192
MAX_RANK_CANDIDATES = 16
_PROTECTED_PARTS = frozenset({
    ".git", ".graphsync", "node_modules", "vendor", ".venv", "__pycache__",
    "secrets", "secret", "private", ".ssh", "credentials", "credential",
})
_PROTECTED_FILE = re.compile(r"(?:^|\.)(?:env|pem|key|p12|pfx|token|password|credential)$", re.I)
# Coverage is deliberately bounded: only the listed roots, files one to four levels
# below them, regular UTF-8 blobs under the byte cap, and non-protected paths are seen.
# Everything else is omitted and counted as truncated, never parsed or ranked.
_LOCAL_STOP = frozenset(
    "a an and are by can do does find for how i in is of on or show the to what where which with "
    "review reviews inspect use used using skill skills task tasks choose chosen select "
    "selected most useful allowed appropriate match matching no none password secret token".split()
)
_NAME = re.compile(r"[^A-Za-z0-9 _./+-]")
SkillId = Annotated[str, Field(pattern=r"^sk_[a-f0-9]{20}$")]
Actor = Literal["owner", "operator"]
ProviderSource = Literal["cloudflare", "ollama", "local-fallback"]
ProviderStateName = Literal["not_requested", "disabled", "unconfigured", "configured", "used", "abstained", "fallback", "invalid"]


class SkillScopeRequest(Contract):
    snapshot_id: UUID
    ref: BranchRef
    commit_sha: CommitSha


class AddSkillSource(SkillScopeRequest):
    kind: Literal["folder", "github"]
    location: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
    branch: Annotated[str, Field(max_length=200)] = ""
    subfolder: Annotated[str, Field(max_length=256)] = ""


class ChangeSkillSource(SkillScopeRequest):
    source_id: UUID
    expected_version: Positive


class SkillEntry(Contract):
    id: SkillId
    path: RepoPath
    root: str
    source_id: UUID | None = None
    source_path: str
    source_revision: str
    name: str
    purpose: str
    version: str
    content_hash: ContentHash
    metadata_hash: ContentHash
    enabled: bool
    review_required: bool
    selection_version: Nonnegative
    actor: Actor | None = None
    decided_at: UtcTimestamp | None = None


class ProviderState(Contract):
    source: ProviderSource
    state: ProviderStateName
    model: str | None = None
    request_count: Nonnegative = 0


class SkillListView(Contract):
    scope: Snapshot
    roots: tuple[str, ...]
    sources: tuple[SkillSourceView, ...]
    local_folders_enabled: bool
    entries: tuple[SkillEntry, ...]
    truncated: bool
    provider: ProviderState


class SkillDetailView(Contract):
    scope: Snapshot
    entry: SkillEntry
    excerpt: str
    truncated: bool
    redacted: bool


class SkillSelectionRequest(SkillScopeRequest):
    path: RepoPath
    expected_version: Nonnegative
    expected_content_hash: ContentHash
    enabled: bool


class SkillSelectionView(Contract):
    scope: Snapshot
    entry: SkillEntry
    stale: bool
    eligible: bool
    version: Positive


class SkillRankRequest(SkillScopeRequest):
    purpose: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]
    max_selected: Annotated[int, Field(strict=True, ge=1, le=8)] = 3
    hosted: bool = False
    decision_provider: Literal['rules', 'ollama', 'cloudflare'] | None = None


class SkillRankView(Contract):
    scope: Snapshot
    candidates: Nonnegative
    selected_ids: tuple[SkillId, ...]
    selected_paths: tuple[RepoPath, ...]
    mode: Literal["model", "fallback", "abstained"]
    reason_code: str
    provider: ProviderState
    confidence: float | None = None
    usage: dict[str, float] = {}
    duration_ms: Nonnegative


@dataclass(frozen=True)
class _Discovered:
    path: str
    root: str
    oid: str
    blob: bytes
    content_hash: str
    name: str
    purpose: str
    version: str
    metadata_hash: str
    source_id: UUID | None = None
    source_path: str = ''
    source_revision: str = ''
    redacted: bool = False


def _protected(path: str) -> bool:
    try:
        protect_path(path)
    except (TypeError, ValueError):
        return True
    lowered = path.casefold()
    parts = path.split("/")
    return any(
        part.casefold() in _PROTECTED_PARTS or _PROTECTED_FILE.search(part) for part in parts[:-1]
    ) or ".graphsync" in lowered


def _frontmatter(text: str) -> tuple[str, str, str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return "", "", ""
    values = {"name": "", "description": "", "version": ""}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().casefold()
        if key in values:
            values[key] = redact_excerpt(value.strip())[0]
    clean = lambda value, limit: _NAME.sub(" ", value)[:limit].strip()  # noqa: E731
    return clean(values["name"], 80), clean(values["description"], 200), clean(values["version"], 40)


def _discover(git: GitSource, ref: str, commit: str) -> tuple[tuple[_Discovered, ...], bool]:
    entries = git.tree(commit, SKILL_ROOTS, max_bytes=MAX_TREE_BYTES)
    selected: list[TreeEntry] = []
    truncated = False
    for entry in entries:
        if entry.mode not in {b"100644", b"100755"}:
            continue
        try:
            path = entry.path.decode("utf-8")
        except UnicodeDecodeError:
            truncated = True
            continue
        if not path.endswith("/SKILL.md") or _protected(path):
            continue
        if entry.size is None or entry.size > MAX_SKILL_BYTES or len(path.split("/")) > 5:
            truncated = True
            continue
        if len(selected) >= MAX_ENTRIES:
            truncated = True
            break
        selected.append(entry)
    blobs = git.blobs(selected)
    found: list[_Discovered] = []
    for entry in selected:
        blob = blobs.get(entry.oid)
        if blob is None or len(blob) > MAX_SKILL_BYTES:
            truncated = True
            continue
        try:
            text = blob.decode("utf-8")
        except UnicodeDecodeError:
            truncated = True
            continue
        if "\x00" in text:
            truncated = True
            continue
        path = entry.path.decode("utf-8")
        root = next((value for value in SKILL_ROOTS if path.startswith(f"{value}/")), "")
        name, purpose, version = _frontmatter(text)
        content_hash = hashlib.sha256(blob).hexdigest()
        name = name or path.split("/")[-2][:80] or "skill"
        metadata = {"name": name, "purpose": purpose, "version": version, "content_hash": content_hash}
        metadata_hash = hashlib.sha256(
            json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        found.append(_Discovered(
            path, root, entry.oid, blob, content_hash, name, purpose,
            version or content_hash[:12], metadata_hash, source_revision=commit,
        ))
    return tuple(sorted(found, key=lambda item: item.path)), truncated


def _external_file(source_id: str, revision: str, file: SourceFile, location: str) -> _Discovered:
    name, purpose, version = _frontmatter(file.text)
    name = name or Path(file.path).parent.name[:80] or Path(location).name[:80] or "skill"
    metadata_hash = hashlib.sha256(json.dumps([name, purpose, version, file.content_hash]).encode()).hexdigest()
    return _Discovered(
        f"@skill-sources/{source_id}/{file.path}", location, revision, file.text.encode(), file.content_hash,
        name, purpose, version or file.content_hash[:12], metadata_hash, UUID(source_id), file.path, revision,
        file.redacted,
    )


def _entry(item: _Discovered, ref: str, selections: dict[str, SkillSelection]) -> SkillEntry:
    selection = selections.get(item.path)
    stale = selection is not None and selection.content_hash != item.content_hash
    return SkillEntry(
        id=f"sk_{hashlib.sha256(f'{ref}\0{item.path}\0{item.content_hash}'.encode('utf-8')).hexdigest()[:20]}",
        path=item.path, root=item.root, source_id=item.source_id, source_path=item.source_path or item.path,
        source_revision=item.source_revision, name=item.name, purpose=item.purpose, version=item.version,
        content_hash=item.content_hash, metadata_hash=item.metadata_hash,
        enabled=bool(selection and selection.enabled and not stale), review_required=stale,
        selection_version=selection.version if selection else 0,
        actor=selection.actor if selection else None,
        decided_at=selection.decided_at if selection else None,
    )


class SkillService:
    """Discovers committed skills, persists explicit selection and routes advisory ranking."""

    def __init__(
        self, database: Database, projects: ProjectService, *,
        decision_factory: Callable[[ModelLimits], DecisionModel | None] = cloudflare_provider,
    ) -> None:
        self._database = database
        self._projects = projects
        self._decision_factory = decision_factory

    def _scope(self, repos: UnitOfWork, request: SkillScopeRequest) -> tuple[Project, Snapshot]:
        project = repos.projects.get()
        if project is None:
            raise ProjectError("project_not_found", "Project does not exist", status=404)
        snapshot = self._projects._board_snapshot(
            repos, project, request.snapshot_id, request.ref, request.commit_sha,
        )
        if snapshot.overlay_hash is not None or snapshot.state == "unavailable":
            raise ProjectError("unsupported_skill_snapshot", "Skills require an available committed snapshot")
        return project, snapshot

    def _git(self, project: Project) -> GitSource:
        try:
            return GitSource(Path(project.repo_root))
        except (GitSourceError, OSError, ValueError):
            raise ProjectError("checkout_unavailable", "The registered Git checkout could not be inspected") from None

    def _discover_at(self, git: GitSource, request: SkillScopeRequest) -> tuple[dict[str, _Discovered], bool]:
        try:
            items, truncated = _discover(git, request.ref, request.commit_sha)
        except (GitSourceError, OSError, ValueError):
            raise ProjectError("skill_discovery_unavailable", "The committed skills could not be read") from None
        return {item.path: item for item in items}, truncated

    def _catalog(self, project: Project, request: SkillScopeRequest, rows: tuple[dict, ...]):
        found, truncated = self._discover_at(self._git(project), request)
        sources = []
        for row in rows:
            local = row["kind"] == "folder"
            revision = row["revision"]
            issue = None
            try:
                if local:
                    revision, manifest = read_folder(row["location"])
                else:
                    manifest = SourceManifest.model_validate_json(row["manifest"])
                truncated |= manifest.truncated
                for file in manifest.files:
                    item = _external_file(row["id"], revision, file, row["location"])
                    found[item.path] = item
            except ProjectError as error:
                issue = str(error)
            location = "Local folder" if local and not folder_roots() else row["location"]
            sources.append(SkillSourceView(
                id=row["id"], kind=row["kind"], location=location, branch=row["branch"],
                subfolder=row["subfolder"], revision=revision, version=row["version"],
                available=issue is None, issue=issue,
            ))
        return found, truncated, tuple(sources)

    def add_source(self, project_id: UUID, request: AddSkillSource) -> SkillListView:
        with self._database.read(project_id) as repos:
            self._scope(repos, request)
        location, branch = request.location, request.branch
        if request.kind == "folder":
            if branch or request.subfolder:
                raise ProjectError("invalid_skill_folder", "Enter the absolute skill folder path.", status=422)
            revision, _ = read_folder(location)
            location = str(Path(location))
            manifest = SourceManifest()
        else:
            location, branch, revision, manifest = read_github(location, branch, request.subfolder)
        with self._database.transaction(project_id) as repos:
            self._scope(repos, request)
            repos.skill_selections.add_source({
                "id": str(uuid4()), "kind": request.kind, "location": location, "branch": branch,
                "subfolder": request.subfolder, "revision": revision, "manifest": manifest.model_dump_json(),
            })
        return self.list(project_id, request)

    def change_source(self, project_id: UUID, request: ChangeSkillSource, *, remove: bool) -> SkillListView:
        with self._database.read(project_id) as repos:
            self._scope(repos, request)
            row = next((s for s in repos.skill_selections.sources() if s["id"] == str(request.source_id)), None)
        if row is None:
            raise ProjectError("skill_source_not_found", "This skill source is unavailable.", status=404)
        if row["version"] != request.expected_version:
            raise WriteConflict("The registered skill source changed")
        if not remove:
            if row["kind"] == "github":
                _, _, revision, manifest = read_github(row["location"], row["branch"], row["subfolder"])
            else:
                revision, _ = read_folder(row["location"])
                manifest = SourceManifest()
        with self._database.transaction(project_id) as repos:
            self._scope(repos, request)
            if remove:
                repos.skill_selections.remove_source(row["id"], row["version"])
            else:
                repos.skill_selections.refresh_source(row["id"], revision, manifest.model_dump_json(), row["version"])
        return self.list(project_id, request)

    def list(self, project_id: UUID, request: SkillScopeRequest) -> SkillListView:
        with self._database.read(project_id) as repos:
            project, snapshot = self._scope(repos, request)
            selections = repos.skill_selections.for_ref(request.ref)
            rows = repos.skill_selections.sources()
        discovered, truncated, sources = self._catalog(project, request, rows)
        entries = tuple(_entry(discovered[path], request.ref, selections) for path in sorted(discovered))
        return SkillListView(
            scope=snapshot, roots=SKILL_ROOTS, entries=entries, truncated=truncated, sources=sources,
            local_folders_enabled=bool(folder_roots()),
            provider=ProviderState(source="local-fallback", state="not_requested"),
        )

    def detail(self, project_id: UUID, request: SkillScopeRequest, path: RepoPath) -> SkillDetailView:
        with self._database.read(project_id) as repos:
            project, snapshot = self._scope(repos, request)
            selections = repos.skill_selections.for_ref(request.ref)
            rows = repos.skill_selections.sources()
        discovered, _, _ = self._catalog(project, request, rows)
        item = discovered.get(path)
        if item is None:
            raise ProjectError("skill_not_found", "No regular skill file exists at that path", status=404)
        excerpt = item.blob.decode("utf-8")[:MAX_DETAIL_BYTES]
        redacted, ranges = redact_excerpt(excerpt)
        return SkillDetailView(
            scope=snapshot, entry=_entry(item, request.ref, selections), excerpt=redacted,
            truncated=len(item.blob) > MAX_DETAIL_BYTES, redacted=item.redacted or bool(ranges),
        )

    def select(self, project_id: UUID, request: SkillSelectionRequest) -> SkillSelectionView:
        now = datetime.now(timezone.utc)
        with self._database.transaction(project_id) as repos:
            project, snapshot = self._scope(repos, request)
            discovered, _, _ = self._catalog(project, request, repos.skill_selections.sources())
            item = discovered.get(request.path)
            if item is None:
                raise ProjectError("skill_not_found", "No regular skill file exists at that path", status=404)
            # A changed source hash is a conflict, not a silent disable: nothing is written
            # and the optimistic version is not bumped. A prior pin stays review_required
            # and ineligible until the operator submits the current hash and version.
            if request.expected_content_hash != item.content_hash:
                raise WriteConflict("Skill source hash changed")
            project, snapshot = self._scope(repos, request)  # recheck the exact ref before writing
            existing = repos.skill_selections.get(request.ref, request.path)
            expected_version = existing.version if existing else 0
            if request.expected_version != expected_version:
                raise WriteConflict("Skill selection version changed")
            if repos.snapshots.get(snapshot.id) is None:
                repos.snapshots.add(snapshot)  # non-integration snapshots must exist before the outbox event
            selection = SkillSelection(
                project_id=project_id, ref=request.ref, path=request.path, enabled=request.enabled,
                version=expected_version + 1, content_hash=request.expected_content_hash,
                actor="operator", decided_at=now,
            )
            saved = repos.skill_selections.save(selection, expected_version=expected_version)
            repos.events.append(
                "capability.selected",
                {"path": request.path, "skill_id": _entry(item, request.ref, {}).id,
                 "enabled": saved.enabled, "stale": False, "actor": "operator", "version": saved.version},
                ref=request.ref, snapshot_id=snapshot.id, timestamp=now,
            )
        return SkillSelectionView(
            scope=snapshot, entry=_entry(item, request.ref, {request.path: saved}),
            stale=False, eligible=saved.enabled, version=saved.version,
        )

    def rank(self, project_id: UUID, request: SkillRankRequest) -> SkillRankView:
        with self._database.read(project_id) as repos:
            project, snapshot = self._scope(repos, request)
            selections = repos.skill_selections.for_ref(request.ref)
            rows = repos.skill_selections.sources()
        discovered, _, _ = self._catalog(project, request, rows)
        entries = tuple(_entry(discovered[path], request.ref, selections) for path in sorted(discovered))
        candidates = tuple(entry for entry in entries if entry.enabled)[:MAX_RANK_CANDIDATES]
        if not candidates:
            return SkillRankView(
                scope=snapshot, candidates=0, selected_ids=(), selected_paths=(), mode="abstained",
                reason_code="no_eligible_skills",
                provider=ProviderState(source="local-fallback", state="not_requested"), duration_ms=0,
            )
        purpose = redact_excerpt(request.purpose)[0]
        # The hosted surface gets a short redacted query and compact public labels only;
        # no path, instruction body, repository text or secret is ever included.
        context = json.dumps(
            {entry.id: {"label": entry.name[:80]} for entry in candidates},
            separators=(",", ":"), ensure_ascii=False,
        )
        limits = ModelLimits(max_input_bytes=4_096, max_output_tokens=64, max_requests=1)
        choice = request.decision_provider or ("cloudflare" if request.hosted else "rules")
        provider = None
        if choice == "ollama":
            from app.integrations.ollama import OllamaDecisionModel
            provider = OllamaDecisionModel()
        elif choice == "cloudflare":
            provider = self._decision_factory(limits)
        max_selected = 1 if choice != "rules" else min(request.max_selected, len(candidates))
        selector = DecisionSelector(provider)
        decision = selector.select(DecisionRequest(
            purpose=purpose, context=context, candidate_ids=tuple(entry.id for entry in candidates),
            max_selected=max_selected, limits=limits,
        ))
        by_id = {entry.id: entry.path for entry in candidates}
        if provider is None or decision.mode == "fallback":
            # T35's fallback tokenizes purpose and context. Opaque IDs are present in
            # context, so it would match every ID. Use purpose-to-safe-name/description
            # words instead; an unrelated purpose abstains.
            selected = self._local_matches(purpose, candidates)[:max_selected]
        else:
            selected = tuple(value for value in decision.selected_ids if value in by_id)
        source, state, model, calls, confidence, usage = self._provider_status(provider, decision, choice)
        if provider is None:
            reason = "local_match" if selected else "no_local_match"
        else:
            reason = decision.reason_code
        mode = "model" if provider is not None and decision.mode == "model" and selected else (
            "fallback" if selected else "abstained"
        )
        return SkillRankView(
            scope=snapshot, candidates=len(candidates), selected_ids=selected,
            selected_paths=tuple(by_id[value] for value in selected), mode=mode, reason_code=reason,
            provider=ProviderState(source=source, state=state, model=model, request_count=calls),
            confidence=confidence, usage=usage, duration_ms=decision.duration_ms,
        )

    @staticmethod
    def _local_matches(purpose: str, candidates: tuple[SkillEntry, ...]) -> tuple[str, ...]:
        """Deterministically match purpose words against safe, redacted public metadata."""
        terms = [
            word for word in re.findall(r"[a-z0-9]+", purpose.casefold())
            if len(word) > 2 and word not in _LOCAL_STOP
        ]
        if not terms:
            return ()
        scored = []
        for entry in candidates:
            safe_words = set(re.findall(r"[a-z0-9]+", f"{entry.name} {entry.purpose}".casefold()))
            hits = sum(1 for term in set(terms) if term in safe_words)
            if hits:
                scored.append((hits, entry))
        scored.sort(key=lambda item: (-item[0], item[1].path))
        return tuple(entry.id for _, entry in scored)

    @staticmethod
    def _provider_status(provider: DecisionModel | None, decision: object, choice: str) -> tuple[
        ProviderSource, ProviderStateName, str | None, int, float | None, dict[str, float]
    ]:
        if choice == "rules":
            return "local-fallback", "not_requested", None, 0, None, {}
        if provider is None:
            probe = probe_cloudflare()
            state: ProviderStateName = "unconfigured" if "token" in probe.detail else "disabled"
            return "local-fallback", state, None, 0, None, {}
        probe = getattr(provider, "probe", None) if choice == "cloudflare" else None
        observed = probe() if callable(probe) else None
        health_state = getattr(observed, "state", None)
        state = "fallback" if decision.reason_code.startswith(("provider_", "input_limit", "invalid_")) else (
            "abstained" if decision.mode == "abstained" else "used"
        )
        if health_state == "unavailable":
            state = "fallback"
        return (
            "ollama" if choice == "ollama" else "cloudflare", state, decision.model_version or getattr(provider, "model_version", None),
            int(getattr(provider, "request_count", 0) or 0),
            getattr(provider, "last_confidence", None),
            dict(getattr(provider, "last_usage", {}) or {}),
        )
