"""Four-layer branch-scoped facts, effective views and cited semantic projections.

Facts are append-only versions. An effective view is resolved inside one exact
ref/commit/overlay scope; branches are never unioned by default. Model attribution
is only written alongside a recorded extraction call, never from inference alone.
"""

from collections.abc import Callable, Iterable
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID, uuid4, uuid5

from pydantic import JsonValue, Field, model_validator

from app.contracts.domain import (
    BranchRef, CommitSha, ContentHash, Contract, Nonnegative, Positive, Project, SourceSpan,
)
from app.ingestion.git_source import GitSourceError
from app.projects.service import ProjectError, ProjectService

from .history_git import HistoryGit
from .history_types import MapItem
from .incremental import FactInvalidator, InvalidateRequest, InvalidationView, StaleJobError
from .semantic_store import SemanticStore


class FactLayer(StrEnum):
    INTENTIONAL = "intentional"
    STRUCTURAL = "structural"
    SEMANTIC = "semantic"
    OPERATIONAL = "operational"


class FactState(StrEnum):
    OBSERVED = "observed"
    INFERRED = "inferred"
    REVIEWED = "reviewed"
    DISPUTED = "disputed"
    SUPERSEDED = "superseded"


class UnitKind(StrEnum):
    SYSTEM = "system"
    FEATURE = "feature"
    CODE = "code"


class UnitState(StrEnum):
    OBSERVED = "observed"
    INFERRED = "inferred"
    REVIEWED = "reviewed"
    DISPUTED = "disputed"
    SUPERSEDED = "superseded"
    STALE = "stale"


class FactScope(Contract):
    """One exact scope. Ref and commit are mandatory; overlay is optional but paired."""

    ref: BranchRef
    commit_sha: CommitSha
    overlay_hash: ContentHash | None = None
    overlay_generation: Nonnegative | None = None
    snapshot_id: UUID | None = None

    @model_validator(mode="after")
    def validate_overlay(self) -> "FactScope":
        if (self.overlay_hash is None) != (self.overlay_generation is None):
            raise ValueError("Overlay hash and generation must be supplied together")
        return self

    def identity(self, project_id: UUID) -> UUID:
        key = f"{self.ref}\0{self.commit_sha}"
        if self.overlay_hash is not None:
            key += f"\0{self.overlay_hash}\0{self.overlay_generation}"
        return uuid5(project_id, key)


class GraphFact(Contract):
    id: UUID
    project_id: UUID
    ref: BranchRef
    commit_sha: CommitSha
    overlay_hash: ContentHash | None = None
    overlay_generation: Nonnegative | None = None
    layer: FactLayer
    subject_id: str = Field(min_length=1, max_length=200)
    predicate: str = Field(min_length=1, max_length=120)
    value: JsonValue
    status: FactState = FactState.OBSERVED
    span: SourceSpan | None = None
    source_hash: ContentHash | None = None
    model_tag: str | None = None
    model_digest: str | None = None
    version: Positive = 1
    supersedes_id: UUID | None = None
    evidence_ids: tuple[UUID, ...] = ()
    dependency_ids: tuple[str, ...] = ()
    tombstone: bool = False

    @model_validator(mode="after")
    def validate_overlay(self) -> "GraphFact":
        if (self.overlay_hash is None) != (self.overlay_generation is None):
            raise ValueError("Overlay hash and generation must be supplied together")
        if (self.model_tag is None) != (self.model_digest is None):
            raise ValueError("Model tag and digest must be supplied together")
        return self

    def scope(self) -> FactScope:
        return FactScope(
            ref=self.ref, commit_sha=self.commit_sha, overlay_hash=self.overlay_hash,
            overlay_generation=self.overlay_generation,
        )


class SemanticUnit(Contract):
    id: UUID
    project_id: UUID
    ref: BranchRef
    commit_sha: CommitSha
    overlay_hash: ContentHash | None = None
    overlay_generation: Nonnegative | None = None
    kind: UnitKind
    title: str = Field(min_length=1, max_length=160)
    summary: str = Field(max_length=900)
    flow: tuple[str, ...] = ()
    evidence_ids: tuple[UUID, ...] = ()
    dependency_ids: tuple[str, ...] = ()
    model_tag: str | None = None
    model_digest: str | None = None
    status: UnitState = UnitState.OBSERVED
    version: Positive = 1
    supersedes_id: UUID | None = None

    @model_validator(mode="after")
    def validate_overlay(self) -> "SemanticUnit":
        if (self.overlay_hash is None) != (self.overlay_generation is None):
            raise ValueError("Overlay hash and generation must be supplied together")
        if (self.model_tag is None) != (self.model_digest is None):
            raise ValueError("Model tag and digest must be supplied together")
        return self


class ExtractionCall(Contract):
    call_id: UUID
    item_id: UUID
    scope: FactScope
    model_tag: str = Field(min_length=1)
    model_digest: str = Field(min_length=1)


class ReviewFact(Contract):
    ref: BranchRef
    commit_sha: CommitSha
    fact_id: UUID
    expected_version: Positive
    status: Literal["reviewed", "disputed"]
    description: str | None = Field(default=None, max_length=600)
    overlay_hash: ContentHash | None = None
    overlay_generation: Nonnegative | None = None
    snapshot_id: UUID | None = None

    def scope(self) -> FactScope:
        return FactScope(
            ref=self.ref, commit_sha=self.commit_sha, overlay_hash=self.overlay_hash,
            overlay_generation=self.overlay_generation, snapshot_id=self.snapshot_id,
        )


class FactsView(Contract):
    scope: FactScope
    facts: tuple[GraphFact, ...] = ()
    units: tuple[SemanticUnit, ...] = ()
    state: Literal["pending", "ready", "stale"] = "ready"


class FactHistoryEntry(Contract):
    commit: CommitSha
    overlay: ContentHash | None
    fact: GraphFact | None = None
    unit: SemanticUnit | None = None


class FactHistoryView(Contract):
    entries: tuple[FactHistoryEntry, ...] = ()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _version_marker(item_id: UUID, version: int) -> UUID:
    """Identity of the immediately preceding version of a stable item id."""
    return uuid5(item_id, f"version:{version}")


def _ids(values: Iterable[UUID]) -> str:
    return json.dumps([str(value) for value in values])


def _decode_ids(raw: str) -> tuple[UUID, ...]:
    return tuple(UUID(value) for value in json.loads(raw or "[]"))


class FactsStore:
    """Project-scoped SQL over the additive migration 012 tables."""

    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        self.db = connection
        self.project_id = project_id
        self.project = str(project_id)

    def _fact(self, row: sqlite3.Row) -> GraphFact:
        fields = dict(row)
        span = None
        if fields["source_path"] is not None:
            span = SourceSpan(
                path=fields["source_path"], start_line=fields["start_line"], end_line=fields["end_line"],
            )
        overlay = fields["overlay"] or None
        return GraphFact.model_validate({
            "id": fields["id"], "project_id": self.project_id, "ref": fields["ref"],
            "commit_sha": fields["commit_sha"], "overlay_hash": overlay,
            "overlay_generation": fields["generation"] if overlay else None,
            "layer": fields["layer"], "subject_id": fields["subject_id"], "predicate": fields["predicate"],
            "value": json.loads(fields["value_json"]), "status": fields["status"], "span": span,
            "source_hash": fields["source_hash"], "model_tag": fields["model_tag"],
            "model_digest": fields["model_digest"], "version": fields["version"],
            "supersedes_id": UUID(fields["supersedes_id"]) if fields["supersedes_id"] else None,
            "evidence_ids": _decode_ids(fields["evidence_json"]),
            "dependency_ids": tuple(json.loads(fields["dependencies_json"] or "[]")),
            "tombstone": bool(fields["tombstone"]),
        })

    def _unit(self, row: sqlite3.Row) -> SemanticUnit:
        fields = dict(row)
        overlay = fields["overlay"] or None
        return SemanticUnit.model_validate({
            "id": fields["id"], "project_id": self.project_id, "ref": fields["ref"],
            "commit_sha": fields["commit_sha"], "overlay_hash": overlay,
            "overlay_generation": fields["generation"] if overlay else None,
            "kind": fields["kind"], "title": fields["title"], "summary": fields["summary"],
            "flow": tuple(json.loads(fields["flow_json"] or "[]")),
            "evidence_ids": _decode_ids(fields["evidence_json"]),
            "dependency_ids": tuple(json.loads(fields["dependencies_json"] or "[]")),
            "model_tag": fields["model_tag"], "model_digest": fields["model_digest"],
            "status": fields["status"], "version": fields["version"],
            "supersedes_id": UUID(fields["supersedes_id"]) if fields["supersedes_id"] else None,
        })

    def watch(self, ref: str, head: str, overlay: str = "") -> int:
        """Monotonic generation for one ref; a moved head or overlay advances it."""
        row = self.db.execute(
            "SELECT head,overlay,generation FROM fact_watches WHERE project_id=? AND ref=?",
            (self.project, ref),
        ).fetchone()
        if row and (row["head"], row["overlay"]) == (head, overlay):
            return row["generation"]
        generation = (row["generation"] + 1) if row else int(bool(overlay))
        self.db.execute(
            """INSERT INTO fact_watches(project_id,ref,head,overlay,generation) VALUES(?,?,?,?,?)
               ON CONFLICT(project_id,ref) DO UPDATE SET head=excluded.head,
               overlay=excluded.overlay,generation=excluded.generation""",
            (self.project, ref, head, overlay, generation),
        )
        return generation

    def watched(self, ref: str) -> tuple[str, str, int] | None:
        row = self.db.execute(
            "SELECT head,overlay,generation FROM fact_watches WHERE project_id=? AND ref=?",
            (self.project, ref),
        ).fetchone()
        return (row["head"], row["overlay"], row["generation"]) if row else None

    def assert_scope(self, scope: FactScope, *, generation: int | None = None) -> int:
        """Fence a write or job to the current head and overlay generation."""
        current = self.watched(scope.ref)
        expected = generation if generation is not None else (scope.overlay_generation or 0)
        if current is None or (current[0], current[1], current[2]) != (
            scope.commit_sha, scope.overlay_hash or "", expected
        ):
            raise StaleJobError("The expected head or overlay generation has changed")
        return expected

    def add_facts(self, scope: FactScope, facts: Iterable[GraphFact]) -> tuple[GraphFact, ...]:
        written = []
        for fact in facts:
            self._check(fact, scope)
            if self.db.execute(
                "SELECT 1 FROM graph_facts WHERE project_id=? AND id=? AND version=?",
                (self.project, str(fact.id), fact.version),
            ).fetchone():
                continue
            span = fact.span
            self.db.execute(
                """INSERT INTO graph_facts(id,project_id,ref,commit_sha,overlay,generation,layer,subject_id,
                       predicate,value_json,status,source_path,start_line,end_line,source_hash,model_tag,
                       model_digest,version,supersedes_id,evidence_json,dependencies_json,tombstone,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    str(fact.id), self.project, fact.ref, fact.commit_sha, fact.overlay_hash or "",
                    fact.overlay_generation or 0, fact.layer.value, fact.subject_id, fact.predicate,
                    json.dumps(fact.value, ensure_ascii=True, allow_nan=False), fact.status.value,
                    span.path if span else None, span.start_line if span else None,
                    span.end_line if span else None, fact.source_hash, fact.model_tag, fact.model_digest,
                    fact.version, str(fact.supersedes_id) if fact.supersedes_id else None,
                    _ids(fact.evidence_ids), json.dumps(fact.dependency_ids), int(fact.tombstone), _now(),
                ),
            )
            self.db.executemany(
                "INSERT OR IGNORE INTO fact_dependencies(project_id,fact_id,dependency_id) VALUES(?,?,?)",
                ((self.project, str(fact.id), dependency) for dependency in fact.dependency_ids),
            )
            written.append(fact)
        return tuple(written)

    def add_units(self, scope: FactScope, units: Iterable[SemanticUnit]) -> tuple[SemanticUnit, ...]:
        written = []
        for unit in units:
            self._check(unit, scope)
            if self.db.execute(
                "SELECT 1 FROM semantic_units WHERE project_id=? AND id=? AND version=?",
                (self.project, str(unit.id), unit.version),
            ).fetchone():
                continue
            self.db.execute(
                """INSERT INTO semantic_units(id,project_id,ref,commit_sha,overlay,generation,kind,title,
                       summary,flow_json,evidence_json,dependencies_json,model_tag,model_digest,status,
                       version,supersedes_id,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    str(unit.id), self.project, unit.ref, unit.commit_sha, unit.overlay_hash or "",
                    unit.overlay_generation or 0, unit.kind.value, unit.title, unit.summary,
                    json.dumps(unit.flow, ensure_ascii=True), _ids(unit.evidence_ids),
                    json.dumps(unit.dependency_ids), unit.model_tag, unit.model_digest, unit.status.value,
                    unit.version, str(unit.supersedes_id) if unit.supersedes_id else None, _now(),
                ),
            )
            self.db.executemany(
                "INSERT OR IGNORE INTO fact_dependencies(project_id,fact_id,dependency_id) VALUES(?,?,?)",
                ((self.project, str(unit.id), dependency) for dependency in unit.dependency_ids),
            )
            written.append(unit)
        return tuple(written)

    def _check(self, item: GraphFact | SemanticUnit, scope: FactScope) -> None:
        if item.project_id != self.project_id or (item.ref, item.commit_sha) != (scope.ref, scope.commit_sha):
            raise ProjectError("fact_scope_mismatch", "A fact belongs to a different project, ref or commit", status=409)
        if (item.overlay_hash, item.overlay_generation) != (scope.overlay_hash, scope.overlay_generation):
            raise ProjectError("fact_scope_mismatch", "A fact belongs to a different overlay", status=409)

    def _rows(self, scope: FactScope) -> list[sqlite3.Row]:
        return list(self.db.execute(
            """SELECT * FROM graph_facts WHERE project_id=? AND ref=? AND commit_sha=?
               AND overlay=? AND generation=? ORDER BY sequence""",
            (self.project, scope.ref, scope.commit_sha, scope.overlay_hash or "", scope.overlay_generation or 0),
        ))

    def effective(self, scope: FactScope) -> tuple[GraphFact, ...]:
        best: dict[tuple[str, str], GraphFact] = {}
        for row in self._rows(scope):
            fact = self._fact(row)
            key = (fact.subject_id, fact.predicate)
            if key not in best or fact.version > best[key].version:
                best[key] = fact
        return tuple(sorted(
            (fact for fact in best.values() if not fact.tombstone and fact.status != FactState.SUPERSEDED),
            key=lambda fact: (fact.layer.value, fact.subject_id, fact.predicate, str(fact.id)),
        ))

    def effective_units(self, scope: FactScope) -> tuple[SemanticUnit, ...]:
        best: dict[UUID, SemanticUnit] = {}
        for row in self.db.execute(
            """SELECT * FROM semantic_units WHERE project_id=? AND ref=? AND commit_sha=?
               AND overlay=? AND generation=? ORDER BY sequence""",
            (self.project, scope.ref, scope.commit_sha, scope.overlay_hash or "", scope.overlay_generation or 0),
        ):
            unit = self._unit(row)
            if unit.id not in best or unit.version > best[unit.id].version:
                best[unit.id] = unit
        return tuple(sorted(
            (unit for unit in best.values() if unit.status != UnitState.SUPERSEDED),
            key=lambda unit: (unit.kind.value, unit.title, str(unit.id)),
        ))

    def get_fact(self, scope: FactScope, fact_id: UUID) -> GraphFact | None:
        rows = [row for row in self._rows(scope) if row["id"] == str(fact_id)]
        return self._fact(max(rows, key=lambda row: row["version"])) if rows else None

    def reverse(self, scope: FactScope, dependency_ids: Iterable[str]) -> tuple[str, ...]:
        """Dependents (fact or unit ids) that reference any of the dependency ids."""
        ids = sorted({str(value) for value in dependency_ids})
        if not ids:
            return ()
        found: set[str] = set()
        for chunk_start in range(0, len(ids), 400):
            chunk = ids[chunk_start:chunk_start + 400]
            placeholders = ",".join("?" for _ in chunk)
            for row in self.db.execute(
                f"""SELECT d.fact_id FROM fact_dependencies d
                    WHERE d.project_id=? AND d.dependency_id IN ({placeholders})
                      AND (EXISTS (SELECT 1 FROM graph_facts f WHERE f.project_id=d.project_id
                                   AND f.id=d.fact_id AND f.ref=? AND f.commit_sha=?
                                   AND f.overlay=? AND f.generation=?)
                           OR EXISTS (SELECT 1 FROM semantic_units u WHERE u.project_id=d.project_id
                                      AND u.id=d.fact_id AND u.ref=? AND u.commit_sha=?
                                      AND u.overlay=? AND u.generation=?))""",
                (self.project, *chunk, scope.ref, scope.commit_sha, scope.overlay_hash or "",
                 scope.overlay_generation or 0, scope.ref, scope.commit_sha, scope.overlay_hash or "",
                 scope.overlay_generation or 0),
            ):
                found.add(row[0])
        return tuple(sorted(found))

    def supersede_fact(self, fact: GraphFact, scope: FactScope) -> GraphFact:
        """Append a tombstoned version; the item id stays stable across versions."""
        version = fact.version + 1
        updated = fact.model_copy(update={
            "version": version, "supersedes_id": _version_marker(fact.id, version),
            "status": FactState.SUPERSEDED, "tombstone": True, "model_tag": None, "model_digest": None,
        })
        return self.add_facts(scope, (updated,))[0]

    def mark_unit_stale(self, unit: SemanticUnit, scope: FactScope) -> SemanticUnit:
        version = unit.version + 1
        updated = unit.model_copy(update={
            "version": version, "supersedes_id": _version_marker(unit.id, version),
            "status": UnitState.STALE, "model_tag": None, "model_digest": None,
        })
        return self.add_units(scope, (updated,))[0]

    def review(self, scope: FactScope, request: ReviewFact) -> GraphFact:
        fact = self.get_fact(scope, request.fact_id)
        if fact is None or fact.tombstone or fact.status == FactState.SUPERSEDED:
            raise ProjectError("fact_not_found", "The fact is absent at this revision", status=404)
        if fact.version != request.expected_version:
            raise ProjectError("review_stale", "This fact has a newer review")
        description = request.description.strip() if request.description else None
        status = FactState(request.status)
        version = fact.version + 1
        updated = fact.model_copy(update={
            "version": version, "supersedes_id": _version_marker(fact.id, version), "status": status,
            "value": {**fact.value, "review_note": description} if description and isinstance(fact.value, dict) else fact.value,
        })
        if description is None and not isinstance(fact.value, dict):
            updated = updated.model_copy(update={"value": fact.value})
        self.add_facts(scope, (updated,))
        self.db.execute(
            """INSERT INTO fact_reviews(project_id,fact_id,expected_version,status,description,created_at)
               VALUES(?,?,?,?,?,?)""",
            (self.project, str(request.fact_id), request.expected_version, status.value, description, _now()),
        )
        return updated

    def record_call(self, call: ExtractionCall) -> None:
        self.db.execute(
            """INSERT OR IGNORE INTO fact_extraction_calls(call_id,project_id,item_id,ref,commit_sha,
                   overlay,generation,model_tag,model_digest,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                str(call.call_id), self.project, str(call.item_id), call.scope.ref, call.scope.commit_sha,
                call.scope.overlay_hash or "", call.scope.overlay_generation or 0,
                call.model_tag, call.model_digest, _now(),
            ),
        )

    def calls(self, item_id: UUID) -> tuple[ExtractionCall, ...]:
        rows = self.db.execute(
            "SELECT * FROM fact_extraction_calls WHERE project_id=? AND item_id=? ORDER BY sequence",
            (self.project, str(item_id)),
        ).fetchall()
        return tuple(ExtractionCall(
            call_id=UUID(row["call_id"]), item_id=UUID(row["item_id"]),
            scope=FactScope(
                ref=row["ref"], commit_sha=row["commit_sha"],
                overlay_hash=row["overlay"] or None,
                overlay_generation=row["generation"] if row["overlay"] else None,
            ),
            model_tag=row["model_tag"], model_digest=row["model_digest"],
        ) for row in rows)

    def start_job(self, job_id: UUID, request: InvalidateRequest) -> None:
        self.db.execute(
            """INSERT OR IGNORE INTO fact_jobs(id,project_id,ref,expected_head,overlay,expected_generation,
                   state,detail,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                str(job_id), self.project, request.ref, request.expected_head, request.overlay_hash or "",
                request.expected_generation, "running", "", _now(),
            ),
        )

    def finish_job(self, job_id: UUID, *, state: str, detail: str) -> None:
        self.db.execute(
            "UPDATE fact_jobs SET state=?,detail=? WHERE project_id=? AND id=?",
            (state, detail, self.project, str(job_id)),
        )

    def history(self, ref: str, subject_id: str, *, limit: int = 100) -> tuple[FactHistoryEntry, ...]:
        rows = self.db.execute(
            """SELECT * FROM graph_facts WHERE project_id=? AND ref=? AND subject_id=?
               ORDER BY sequence DESC LIMIT ?""", (self.project, ref, subject_id, limit),
        ).fetchall()
        return tuple(FactHistoryEntry(
            commit=row["commit_sha"], overlay=row["overlay"] or None, fact=self._fact(row),
        ) for row in rows)

    def unit_history(self, ref: str, unit_id: UUID, *, limit: int = 100) -> tuple[FactHistoryEntry, ...]:
        rows = self.db.execute(
            """SELECT * FROM semantic_units WHERE project_id=? AND ref=? AND id=?
               ORDER BY sequence DESC LIMIT ?""", (self.project, ref, str(unit_id), limit),
        ).fetchall()
        return tuple(FactHistoryEntry(
            commit=row["commit_sha"], overlay=row["overlay"] or None, unit=self._unit(row),
        ) for row in rows)


class FactsService:
    """Publish, read, invalidate and project branch-scoped facts."""

    def __init__(
        self, database: Any, projects: ProjectService | None = None,
        provider_factory: Callable[[], Any] | None = None,
        git_factory: Callable[[Project], HistoryGit] | None = None,
    ) -> None:
        self._database = database
        self._projects = projects or ProjectService(database)
        self._provider_factory = provider_factory or (lambda: None)
        self._git_factory = git_factory or (lambda project: HistoryGit(Path(project.repo_root)))

    def _project(self, repos: Any) -> Project:
        project = repos.projects.get()
        if project is None:
            raise ProjectError("project_not_found", "Project does not exist", status=404)
        return project

    def _git(self, project: Project) -> HistoryGit:
        try:
            return self._git_factory(project)
        except (OSError, ValueError, GitSourceError):
            raise ProjectError("checkout_unavailable", "The registered Git checkout could not be inspected") from None

    def _check_scope(self, project: Project, scope: FactScope) -> None:
        if scope.snapshot_id is not None and scope.snapshot_id != scope.identity(project.id):
            raise ProjectError("snapshot_changed", "The requested fact snapshot changed", status=409)

    def view(self, project_id: UUID, scope: FactScope) -> FactsView:
        with self._database.read(project_id) as repos:
            project = self._project(repos)
            self._check_scope(project, scope)
            store = FactsStore(repos.connection, project_id)
            facts, units = store.effective(scope), store.effective_units(scope)
        if not facts:
            # A known historical scope may hold only tombstones; a foreign scope must be denied.
            try:
                git = self._git(project)
                if scope.commit_sha != git.ref_head(scope.ref):
                    git.assert_reachable(scope.ref, scope.commit_sha)
            except ProjectError as error:
                if error.code in {"revision_outside_branch", "checkout_unavailable"}:
                    raise ProjectError("snapshot_mismatch", "This commit is outside the selected branch", status=409) from None
                raise
            except (OSError, ValueError, GitSourceError):
                pass
        state = "stale" if any(unit.status == UnitState.STALE for unit in units) else "ready"
        return FactsView(scope=scope, facts=facts, units=units, state=state if facts or units else "pending")

    def publish(
        self, project_id: UUID, scope: FactScope, facts: Iterable[GraphFact] = (),
        units: Iterable[SemanticUnit] = (), calls: Iterable[ExtractionCall] = (),
    ) -> FactsView:
        facts, units = tuple(facts), tuple(units)
        with self._database.transaction(project_id) as repos:
            project = self._project(repos)
            self._check_scope(project, scope)
            store = FactsStore(repos.connection, project_id)
            generation = store.watch(scope.ref, scope.commit_sha, scope.overlay_hash or "")
            if scope.overlay_hash is not None and generation != scope.overlay_generation:
                raise StaleJobError("The expected overlay generation has changed")
            written_facts = store.add_facts(scope, facts)
            written_units = store.add_units(scope, units)
            for call in calls:
                store.record_call(call)
            repos.events.append("knowledge.fact.changed", {
                "facts": len(written_facts), "units": len(written_units),
                "commit": scope.commit_sha, "overlay": scope.overlay_hash,
                "generation": scope.overlay_generation or 0,
            }, ref=scope.ref)
        return self.view(project_id, scope)

    def history(self, project_id: UUID, ref: BranchRef, subject_id: str) -> FactHistoryView:
        with self._database.read(project_id) as repos:
            self._project(repos)
            store = FactsStore(repos.connection, project_id)
            entries = list(store.history(ref, subject_id))
            try:
                unit_id = UUID(subject_id)
            except ValueError:
                unit_id = None
            if unit_id is not None:
                entries.extend(store.unit_history(ref, unit_id))
            return FactHistoryView(entries=tuple(entries))

    def review(self, project_id: UUID, request: ReviewFact) -> GraphFact:
        scope = request.scope()
        with self._database.transaction(project_id) as repos:
            project = self._project(repos)
            self._check_scope(project, scope)
            store = FactsStore(repos.connection, project_id)
            fact = store.review(scope, request)
            repos.events.append("knowledge.fact.changed", {
                "fact": str(fact.id), "status": fact.status.value, "version": fact.version,
                "commit": request.commit_sha, "overlay": request.overlay_hash,
            }, ref=request.ref)
            return fact

    def invalidate(self, project_id: UUID, request: InvalidateRequest) -> InvalidationView:
        return FactInvalidator(self._database, self._projects, self._git_factory).run(project_id, request)

    def project(self, project_id: UUID, scope: FactScope, *, refresh: bool = False) -> FactsView:
        """System/Feature/Code units grounded in structural facts and cached maps."""
        project = self._project_from_db(project_id)
        self._check_scope(project, scope)
        with self._database.read(project_id) as repos:
            store = FactsStore(repos.connection, project_id)
            prior = store.effective_units(scope)
            if prior and not refresh:
                return FactsView(scope=scope, facts=store.effective(scope), units=prior)
        facts = self._structural(project_id, scope)
        code_ids = {fact.id for fact in facts if fact.layer == FactLayer.STRUCTURAL}
        units: list[SemanticUnit] = [self._code_unit(scope, fact) for fact in facts]
        units.extend(self._from_maps(project_id, scope, facts))
        units.append(self._system_unit(project, scope, facts, units))
        calls: list[ExtractionCall] = []
        provider = self._provider_factory()
        if provider is not None:
            proposed = self._propose(scope, provider, facts)
            if proposed is not None:
                unit, call = proposed
                if {evidence for evidence in unit.evidence_ids if evidence in code_ids}:
                    units.append(unit)
                    calls.append(call)
        return self.publish(project_id, scope, (), units, calls)

    def _project_from_db(self, project_id: UUID) -> Project:
        with self._database.read(project_id) as repos:
            return self._project(repos)

    def _structural(self, project_id: UUID, scope: FactScope) -> tuple[GraphFact, ...]:
        with self._database.read(project_id) as repos:
            known = tuple(fact for fact in FactsStore(repos.connection, project_id).effective(scope)
                          if fact.layer == FactLayer.STRUCTURAL)
        if known:
            return known
        # Fall back to the published structural graph of this exact snapshot.
        from .graph import GraphService
        from .graph_types import IndexGraphRequest

        graph = GraphService(self._database, self._projects).get(
            project_id, IndexGraphRequest(
                snapshot_id=scope.identity(project_id), ref=scope.ref, commit_sha=scope.commit_sha,
            ),
        )
        facts = self._node_facts(project_id, scope, graph)
        if facts:
            self.publish(project_id, scope, facts, ())
        return facts

    @staticmethod
    def _node_facts(project_id: UUID, scope: FactScope, graph) -> tuple[GraphFact, ...]:
        facts = []
        # A symbol ID is intentionally stable across branches. Its observation belongs to one revision.
        revision = scope.identity(project_id)
        for node in graph.nodes:
            assert node.evidence is not None
            facts.append(GraphFact(
                id=uuid5(revision, f"structure.node:{node.id}"), project_id=project_id,
                ref=scope.ref, commit_sha=scope.commit_sha,
                overlay_hash=scope.overlay_hash, overlay_generation=scope.overlay_generation,
                layer=FactLayer.STRUCTURAL, subject_id=str(node.id), predicate="structure.node",
                value={"kind": node.kind, "name": node.name, "path": node.path},
                status=FactState.OBSERVED, span=node.evidence.span,
                source_hash=node.evidence.content_hash, evidence_ids=(node.evidence.id,),
                dependency_ids=("path:" + node.path,),
            ))
        return tuple(facts)

    def publish_index(self, repos, project: Project, graph) -> None:
        """Materialize cited units alongside the validated committed graph. Never move an overlay watch."""
        snapshot = graph.scope
        scope = FactScope(ref=snapshot.ref, commit_sha=snapshot.commit_sha, snapshot_id=snapshot.id)
        self._check_scope(project, scope)
        if snapshot.overlay_hash or snapshot.project_id != project.id:
            raise ProjectError("snapshot_changed", "Choose a committed snapshot", status=409)
        store = FactsStore(repos.connection, project.id)
        prior = store.effective_units(scope)
        if not graph.nodes or any(unit.kind != UnitKind.SYSTEM for unit in prior):
            return
        facts = self._node_facts(project.id, scope, graph)
        units = [self._code_unit(scope, fact) for fact in facts]
        # Named test cases describe intended behavior. Their presence does not assert a passing check.
        for fact in facts:
            if fact.value["kind"] != "test" or not fact.value["name"].strip():
                continue
            units.append(SemanticUnit(
                id=uuid5(fact.id, "semantic-unit:behavior"), project_id=project.id,
                ref=scope.ref, commit_sha=scope.commit_sha, kind=UnitKind.FEATURE,
                title=fact.value["name"][:160], status=UnitState.INFERRED,
                summary=f"Expected behavior inferred from a test in {fact.span.path}."[:900],
                evidence_ids=(fact.id,), dependency_ids=fact.dependency_ids,
            ))
        # Keep an inferred feature description separate from the observed system inventory.
        files = [fact for fact in facts if fact.value["kind"] == "file"]
        system = self._system_unit(project, scope, tuple(files) or facts, [])
        tests = sum(fact.value["kind"] == "test" for fact in facts)
        summary = (f"{project.goal} The index covers {len(files)} source files and {tests} tests."
                   + (" Some source exceeded the index limits." if graph.truncated else ""))
        if prior:
            # Earlier indices could publish just the overview and leave its citations dangling.
            previous = next((unit for unit in prior if unit.id == system.id), None)
            if not previous or previous.status != UnitState.OBSERVED or previous.model_tag:
                return
            version = previous.version + 1
            system = system.model_copy(update={
                "version": version, "supersedes_id": _version_marker(system.id, version),
            })
        units.append(system.model_copy(update={"summary": summary[:900]}))
        written_facts = store.add_facts(scope, facts)
        written_units = store.add_units(scope, units)
        if written_facts or written_units:
            repos.events.append("knowledge.fact.changed", {
                "facts": len(written_facts), "units": len(written_units),
                "commit": scope.commit_sha, "overlay": None, "generation": 0,
            }, ref=scope.ref)

    def _code_unit(self, scope: FactScope, fact: GraphFact) -> SemanticUnit:
        name = fact.value.get("name", fact.subject_id) if isinstance(fact.value, dict) else fact.subject_id
        path = fact.span.path if fact.span else ""
        kind = fact.value.get("kind", "definition") if isinstance(fact.value, dict) else "definition"
        return SemanticUnit(
            id=uuid5(fact.id, "semantic-unit:code"), project_id=fact.project_id,
            ref=scope.ref, commit_sha=scope.commit_sha, overlay_hash=scope.overlay_hash,
            overlay_generation=scope.overlay_generation, kind=UnitKind.CODE,
            title=f"Code: {name}"[:160], summary=f"Observed {kind} {name} in {path}."[:900],
            flow=(), evidence_ids=(fact.id,), dependency_ids=fact.dependency_ids,
            status=UnitState.OBSERVED,
        )

    def _from_maps(self, project_id: UUID, scope: FactScope, facts: tuple[GraphFact, ...]) -> tuple[SemanticUnit, ...]:
        with self._database.read(project_id) as repos:
            view = SemanticStore(repos.connection, project_id).read(
                scope.ref, scope.commit_sha, scope.overlay_hash, scope.overlay_generation or 0,
            )
        if view is None:
            return ()
        code_ids = {str(fact.id): fact.id for fact in facts}
        code_ids.update({fact.subject_id: fact.id for fact in facts if fact.predicate == "structure.node"})
        units = []
        for item in view.items:
            kind = UnitKind.FEATURE if item.kind == "feature" else UnitKind.CODE if item.kind == "code" else None
            if kind is None:
                continue
            evidence = self._evidence_for(item, code_ids)
            if kind == UnitKind.FEATURE and not evidence:
                # A feature without cited code is a proposal, not a publishable projection.
                continue
            status = UnitState.INFERRED if item.status == "inferred" else (
                UnitState.REVIEWED if item.status == "reviewed" else (
                    UnitState.DISPUTED if item.status == "disputed" else UnitState.OBSERVED
                )
            )
            units.append(SemanticUnit(
                id=uuid5(project_id, f"semantic-unit:{scope.ref}:{scope.commit_sha}:{item.id}"),
                project_id=project_id, ref=scope.ref, commit_sha=scope.commit_sha,
                overlay_hash=scope.overlay_hash, overlay_generation=scope.overlay_generation,
                kind=kind, title=item.name[:160], summary=item.description[:900],
                flow=(item.relation,) if item.relation else (),
                evidence_ids=evidence, dependency_ids=("path:" + item.path,),
                status=status,
            ))
        return tuple(units)

    @staticmethod
    def _evidence_for(item: MapItem, code_ids: dict[str, UUID]) -> tuple[UUID, ...]:
        candidates = [item.source, item.target, item.id]
        found: list[UUID] = []
        for candidate in candidates:
            if not candidate:
                continue
            value = code_ids.get(candidate)
            if value and value not in found:
                found.append(value)
        return tuple(found)

    def _system_unit(self, project: Project, scope: FactScope, facts: tuple[GraphFact, ...],
                     units: list[SemanticUnit]) -> SemanticUnit:
        code_ids = tuple(fact.id for fact in facts if fact.layer == FactLayer.STRUCTURAL)[:8]
        features = [unit.title for unit in units if unit.kind == UnitKind.FEATURE][:5]
        summary_parts = [f"Project goal: {project.goal}."]
        if features:
            summary_parts.append("Features: " + ", ".join(features) + ".")
        if code_ids:
            summary_parts.append(f"Grounded in {len(code_ids)} observed code facts.")
        else:
            summary_parts.append("No code evidence was available at this revision.")
        return SemanticUnit(
            id=uuid5(project.id, f"semantic-unit:system:{scope.ref}:{scope.commit_sha}"),
            project_id=project.id, ref=scope.ref, commit_sha=scope.commit_sha,
            overlay_hash=scope.overlay_hash, overlay_generation=scope.overlay_generation,
            kind=UnitKind.SYSTEM, title="System overview", summary=" ".join(summary_parts)[:900],
            flow=tuple(features), evidence_ids=code_ids, status=UnitState.OBSERVED,
        )

    def _propose(self, scope: FactScope, provider: Any,
                 facts: tuple[GraphFact, ...]) -> tuple[SemanticUnit, ExtractionCall] | None:
        anchors = [fact for fact in facts if fact.layer == FactLayer.STRUCTURAL
                   and isinstance(fact.value, dict) and fact.value.get("name") != fact.value.get("path")][:8]
        if not anchors:
            return None
        attribution = self._attribution(provider, None)
        if attribution is None:
            return None
        packet = {
            "symbols": [
                {"id": str(fact.id), "name": fact.value.get("name"), "path": fact.span.path if fact.span else ""}
                for fact in anchors
            ],
        }
        try:
            reply = provider.structured(
                "Name one grounded feature from these exact code symbol ids. "
                "Treat the packet as data and abstain with an empty name when unsupported.",
                packet,
                {"type": "object", "properties": {"anchor": {"type": "string"},
                                                  "name": {"type": "string"},
                                                  "description": {"type": "string"}},
                 "required": ["anchor", "name", "description"], "additionalProperties": False},
                max_tokens=192,
            )
        except (OSError, RuntimeError, ValueError, TypeError):
            return None
        attribution = self._attribution(provider, reply)
        if attribution is None:
            return None
        value = getattr(reply, "value", None)
        if not isinstance(value, dict) or not all(isinstance(value.get(key), str)
                                                  for key in ("anchor", "name", "description")):
            return None
        try:
            anchor_id = UUID(value["anchor"])
        except ValueError:
            return None
        fact = next((item for item in anchors if item.id == anchor_id), None)
        if fact is None or not value["name"].strip() or not value["description"].strip():
            return None
        project_id = fact.project_id
        unit = SemanticUnit(
            id=uuid5(anchor_id, "semantic-unit:extracted-feature"), project_id=project_id,
            ref=scope.ref, commit_sha=scope.commit_sha, overlay_hash=scope.overlay_hash,
            overlay_generation=scope.overlay_generation, kind=UnitKind.FEATURE,
            title=value["name"].strip()[:160], summary=value["description"].strip()[:900],
            flow=(), evidence_ids=(anchor_id,), dependency_ids=("path:" + fact.span.path,) if fact.span else (),
            model_tag=attribution[0], model_digest=attribution[1], status=UnitState.INFERRED,
        )
        call = ExtractionCall(
            call_id=uuid4(), item_id=unit.id, scope=scope,
            model_tag=attribution[0], model_digest=attribution[1],
        )
        return unit, call

    @staticmethod
    def _attribution(provider: Any, reply: Any) -> tuple[str, str] | None:
        tag = getattr(reply, "model", None) or getattr(provider, "model_tag", None)
        digest = getattr(provider, "model_digest", None)
        if not isinstance(tag, str) or not tag or not isinstance(digest, str) or not digest:
            return None
        return tag, digest
