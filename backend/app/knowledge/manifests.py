"""Versioned, branch-aware context manifests with honest delivery and ack state.

A manifest is derived from one exact ref/commit scope. Subscriptions are per branch;
invalidating one branch never changes another branch's subscription. A delta is only
``delivered`` after ``next_turn`` has handed it to a worker, and only ``acked`` after
that worker acknowledges the delivered version. Pending is never represented as sent.
"""

from datetime import datetime, timezone
import json
from typing import Literal
from uuid import UUID, uuid5

from pydantic import Field

from app.contracts.domain import BranchRef, CommitSha, ContentHash, Contract, Nonnegative, Positive
from app.db import Database
from app.projects.service import ProjectError

from .facts import FactScope


DeliveryState = Literal["pending", "delivered", "acked"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


DDL = (
    """CREATE TABLE IF NOT EXISTS context_manifests (
        project_id TEXT NOT NULL REFERENCES projects(id),
        ref TEXT NOT NULL,
        commit_sha TEXT NOT NULL,
        overlay TEXT NOT NULL DEFAULT '',
        generation INTEGER NOT NULL DEFAULT 0,
        version INTEGER NOT NULL CHECK(version > 0),
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(project_id, ref, version)
    ) STRICT""",
    """CREATE TABLE IF NOT EXISTS context_subscriptions (
        project_id TEXT NOT NULL REFERENCES projects(id),
        session_id TEXT NOT NULL,
        ref TEXT NOT NULL,
        delivered_version INTEGER NOT NULL DEFAULT 0,
        acked_version INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT NOT NULL,
        PRIMARY KEY(project_id, session_id, ref)
    ) STRICT""",
    """CREATE TABLE IF NOT EXISTS context_deltas (
        project_id TEXT NOT NULL REFERENCES projects(id),
        session_id TEXT NOT NULL,
        ref TEXT NOT NULL,
        from_version INTEGER NOT NULL,
        to_version INTEGER NOT NULL CHECK(to_version > 0),
        payload_json TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('pending','delivered','acked')),
        created_at TEXT NOT NULL,
        PRIMARY KEY(project_id, session_id, ref, to_version)
    ) STRICT""",
    "CREATE INDEX IF NOT EXISTS context_manifests_scope ON context_manifests(project_id, ref, commit_sha)",
)


_ENSURED: set[int] = set()


def ensure_schema(database: Database) -> None:
    """Add the manifest tables additively; no shared migration is required on this branch."""
    if id(database) in _ENSURED:
        return
    with database.transaction(_SCHEMA_PROJECT) as repos:
        for statement in DDL:
            repos.connection.execute(statement)
    _ENSURED.add(id(database))


# DDL creation opens a transaction for a project id. SQLite only checks foreign keys on
# DML, so a deterministic placeholder is sufficient for schema bootstrap.
_SCHEMA_PROJECT = UUID("00000000-0000-0000-0000-000000000001")


class ContextRecord(Contract):
    id: str = Field(min_length=1, max_length=200)
    kind: Literal["system", "feature", "code", "fact", "graph", "decision"]
    title: str = Field(max_length=200)
    text: str = Field(max_length=900)
    status: str = Field(max_length=40)
    ref: str
    commit_sha: str
    path: str | None = None
    evidence_id: str | None = None


class ContextManifest(Contract):
    id: UUID
    project_id: UUID
    ref: BranchRef
    commit_sha: CommitSha
    overlay_hash: ContentHash | None = None
    generation: Nonnegative = 0
    version: Positive
    records: tuple[ContextRecord, ...] = ()
    created_at: str


class Subscription(Contract):
    project_id: UUID
    session_id: str = Field(min_length=1, max_length=120)
    ref: BranchRef
    delivered_version: Nonnegative = 0
    acked_version: Nonnegative = 0
    latest_version: Nonnegative = 0
    state: DeliveryState = "pending"
    updated_at: str


class ContextDelta(Contract):
    session_id: str
    ref: BranchRef
    from_version: Nonnegative
    to_version: Positive
    added: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    state: DeliveryState = "pending"
    created_at: str = ""


class ContextSnapshot(Contract):
    subscription: Subscription
    manifest: ContextManifest | None = None
    delta: ContextDelta | None = None
    pending: bool = False
    delivered: bool = False
    acked: bool = False
    note: str = "No manifest has been published for this branch yet."


def _manifest_id(project_id: UUID, ref: str, version: int) -> UUID:
    return uuid5(project_id, f"context-manifest:{ref}:{version}")


def _records(payload: str) -> tuple[ContextRecord, ...]:
    return tuple(ContextRecord.model_validate(item) for item in json.loads(payload))


class ManifestService:
    def __init__(self, database: Database) -> None:
        self._database = database

    def _ensure(self) -> None:
        ensure_schema(self._database)

    @staticmethod
    def _manifest(row) -> ContextManifest:
        fields = dict(row)
        return ContextManifest(
            id=_manifest_id(UUID(fields["project_id"]), fields["ref"], fields["version"]),
            project_id=UUID(fields["project_id"]), ref=fields["ref"],
            commit_sha=fields["commit_sha"], overlay_hash=fields["overlay"] or None,
            generation=fields["generation"], version=fields["version"],
            records=_records(fields["payload_json"]), created_at=fields["created_at"],
        )

    @staticmethod
    def _latest_version(repos, project_id: UUID, ref: str) -> int:
        row = repos.connection.execute(
            "SELECT MAX(version) FROM context_manifests WHERE project_id=? AND ref=?",
            (str(project_id), ref),
        ).fetchone()
        return int(row[0] or 0)

    @staticmethod
    def _manifest_at(repos, project_id: UUID, ref: str, version: int) -> ContextManifest | None:
        row = repos.connection.execute(
            "SELECT * FROM context_manifests WHERE project_id=? AND ref=? AND version=?",
            (str(project_id), ref, version),
        ).fetchone()
        return ManifestService._manifest(row) if row else None

    def publish(
        self, project_id: UUID, scope: FactScope, records: tuple[ContextRecord, ...] | list[ContextRecord],
        *, invalidate: bool = True,
    ) -> ContextManifest:
        self._ensure()
        records = tuple(records)
        with self._database.transaction(project_id) as repos:
            version = self._latest_version(repos, project_id, scope.ref) + 1
            payload = json.dumps([record.model_dump(mode="json") for record in records], ensure_ascii=True)
            repos.connection.execute(
                """INSERT INTO context_manifests(project_id,ref,commit_sha,overlay,generation,version,
                       payload_json,created_at) VALUES(?,?,?,?,?,?,?,?)""",
                (str(project_id), scope.ref, scope.commit_sha, scope.overlay_hash or "",
                 scope.overlay_generation or 0, version, payload, _now()),
            )
            if invalidate:
                repos.connection.execute(
                    """UPDATE context_subscriptions SET updated_at=? WHERE project_id=? AND ref=?""",
                    (_now(), str(project_id), scope.ref),
                )
            repos.events.append("context.invalidated", {
                "ref": scope.ref, "commit": scope.commit_sha, "version": version,
                "records": len(records), "invalidate": bool(invalidate),
            }, ref=scope.ref)
            return self._manifest_at(repos, project_id, scope.ref, version)  # type: ignore[return-value]

    def subscribe(self, project_id: UUID, session_id: str, scope: FactScope) -> Subscription:
        self._ensure()
        with self._database.transaction(project_id) as repos:
            repos.connection.execute(
                """INSERT OR IGNORE INTO context_subscriptions(project_id,session_id,ref,delivered_version,
                       acked_version,updated_at) VALUES(?,?,?,0,0,?)""",
                (str(project_id), session_id, scope.ref, _now()),
            )
        return self.state(project_id, session_id, scope.ref).subscription

    def invalidate(
        self, project_id: UUID, scope: FactScope, records: tuple[ContextRecord, ...] | list[ContextRecord],
    ) -> ContextManifest:
        """Publish a new version; only subscribers of this ref become pending."""
        return self.publish(project_id, scope, records, invalidate=True)

    @staticmethod
    def _subscription(repos, project_id: UUID, session_id: str, ref: str | None) -> tuple[str, object]:
        rows = list(repos.connection.execute(
            "SELECT * FROM context_subscriptions WHERE project_id=? AND session_id=? ORDER BY ref",
            (str(project_id), session_id),
        ))
        if ref is None:
            if not rows:
                raise ProjectError("subscription_not_found", "No context subscription exists for this session", status=404)
            if len(rows) > 1:
                raise ProjectError("subscription_ambiguous", "Choose which branch subscription to read", status=409)
            row = rows[0]
        else:
            row = next((item for item in rows if item["ref"] == ref), None)
            if row is None:
                raise ProjectError("subscription_not_found", "This session is not subscribed to that branch", status=404)
        return row["ref"], row

    @staticmethod
    def _snapshot(repos, project_id: UUID, row, ref: str) -> ContextSnapshot:
        fields = dict(row)
        latest = ManifestService._latest_version(repos, project_id, ref)
        delivered = int(fields["delivered_version"])
        acked = int(fields["acked_version"])
        pending = latest > delivered
        state: DeliveryState = "acked" if latest > 0 and acked >= latest else (
            "delivered" if latest > 0 and delivered >= latest else "pending"
        )
        manifest = ManifestService._manifest_at(repos, project_id, ref, latest) if latest else None
        delta_row = repos.connection.execute(
            """SELECT * FROM context_deltas WHERE project_id=? AND session_id=? AND ref=?
               ORDER BY to_version DESC LIMIT 1""",
            (str(project_id), fields["session_id"], ref),
        ).fetchone()
        delta = ManifestService._decode_delta(delta_row) if delta_row else None
        if pending and (delta is None or delta.to_version != latest):
            delta = ManifestService._compute_delta(repos, project_id, fields["session_id"], ref, delivered, latest)
        if latest == 0:
            note = "No manifest has been published for this branch yet."
        elif pending:
            note = f"Version {latest} is pending. It has not been delivered to this session."
        elif acked < latest:
            note = f"Version {latest} was delivered to this session but has not been acknowledged."
        else:
            note = f"Version {latest} was delivered and acknowledged."
        return ContextSnapshot(
            subscription=Subscription(
                project_id=project_id, session_id=fields["session_id"], ref=ref,
                delivered_version=delivered, acked_version=acked, latest_version=latest,
                state=state, updated_at=fields["updated_at"],
            ),
            manifest=manifest, delta=delta, pending=pending,
            delivered=latest > 0 and not pending, acked=latest > 0 and acked >= latest, note=note,
        )

    @staticmethod
    def _decode_delta(row) -> ContextDelta:
        fields = dict(row)
        payload = json.loads(fields["payload_json"])
        return ContextDelta(
            session_id=fields["session_id"], ref=fields["ref"],
            from_version=fields["from_version"], to_version=fields["to_version"],
            added=tuple(payload.get("added", ())), changed=tuple(payload.get("changed", ())),
            removed=tuple(payload.get("removed", ())), state=fields["state"],
            created_at=fields["created_at"],
        )

    @staticmethod
    def _compute_delta(
        repos, project_id: UUID, session_id: str, ref: str, from_version: int, to_version: int,
    ) -> ContextDelta:
        before = ManifestService._manifest_at(repos, project_id, ref, from_version) if from_version else None
        after = ManifestService._manifest_at(repos, project_id, ref, to_version)
        old = {record.id: record for record in (before.records if before else ())}
        new = {record.id: record for record in (after.records if after else ())}
        added = tuple(sorted(new.keys() - old.keys()))
        removed = tuple(sorted(old.keys() - new.keys()))
        changed = tuple(sorted(
            key for key in old.keys() & new.keys()
            if (old[key].text, old[key].status, old[key].path) != (new[key].text, new[key].status, new[key].path)
        ))
        return ContextDelta(
            session_id=session_id, ref=ref, from_version=from_version, to_version=to_version,
            added=added, changed=changed, removed=removed, state="pending", created_at=_now(),
        )

    def _build_delta(
        self, repos, project_id: UUID, session_id: str, ref: str, from_version: int, to_version: int,
    ) -> ContextDelta:
        delta = self._compute_delta(repos, project_id, session_id, ref, from_version, to_version)
        payload = json.dumps({"added": delta.added, "changed": delta.changed,
                              "removed": delta.removed}, ensure_ascii=True)
        repos.connection.execute(
            """INSERT OR REPLACE INTO context_deltas(project_id,session_id,ref,from_version,to_version,
                   payload_json,state,created_at) VALUES(?,?,?,?,?,?,?,?)""",
            (str(project_id), session_id, ref, from_version, to_version, payload, "pending", _now()),
        )
        return delta

    @staticmethod
    def _current(repos, project_id: UUID, session_id: str, ref: str | None) -> ContextSnapshot:
        resolved, row = ManifestService._subscription(repos, project_id, session_id, ref)
        return ManifestService._snapshot(repos, project_id, row, resolved)

    def state(self, project_id: UUID, session_id: str, ref: str | None = None) -> ContextSnapshot:
        self._ensure()
        with self._database.read(project_id) as repos:
            return self._current(repos, project_id, session_id, ref)

    def pending(self, project_id: UUID, session_id: str, ref: str | None = None) -> tuple[ContextDelta, ...]:
        snapshot = self.state(project_id, session_id, ref)
        return (snapshot.delta,) if snapshot.pending and snapshot.delta else ()

    def next_turn(self, project_id: UUID, session_id: str, ref: str | None = None) -> ContextSnapshot:
        """Hand the newest pending delta to the worker and mark it delivered, never earlier."""
        self._ensure()
        with self._database.transaction(project_id) as repos:
            resolved, row = self._subscription(repos, project_id, session_id, ref)
            snapshot = self._snapshot(repos, project_id, row, resolved)
            if snapshot.pending and snapshot.delta is not None:
                delta = self._build_delta(
                    repos, project_id, session_id, resolved,
                    snapshot.delta.from_version, snapshot.delta.to_version,
                )
                repos.connection.execute(
                    """UPDATE context_deltas SET state='delivered' WHERE project_id=? AND session_id=?
                       AND ref=? AND to_version=?""",
                    (str(project_id), session_id, resolved, delta.to_version),
                )
                repos.connection.execute(
                    """UPDATE context_subscriptions SET delivered_version=?, updated_at=?
                       WHERE project_id=? AND session_id=? AND ref=?""",
                    (delta.to_version, _now(), str(project_id), session_id, resolved),
                )
                repos.events.append("context.delivered", {
                    "session": session_id, "ref": resolved, "from": delta.from_version,
                    "to": delta.to_version,
                }, ref=resolved)
            return self._current(repos, project_id, session_id, resolved)

    def ack(self, project_id: UUID, session_id: str, version: Positive, ref: str | None = None) -> ContextSnapshot:
        """Acknowledge exactly the delivered version; stale or future acks are rejected."""
        self._ensure()
        with self._database.transaction(project_id) as repos:
            resolved, row = self._subscription(repos, project_id, session_id, ref)
            fields = dict(row)
            delivered = int(fields["delivered_version"])
            if version <= 0 or version != delivered:
                raise ProjectError("ack_stale", "Acknowledge the version delivered on the last turn", status=409)
            repos.connection.execute(
                """UPDATE context_subscriptions SET acked_version=?, updated_at=?
                   WHERE project_id=? AND session_id=? AND ref=?""",
                (version, _now(), str(project_id), session_id, resolved),
            )
            repos.connection.execute(
                """UPDATE context_deltas SET state='acked' WHERE project_id=? AND session_id=?
                   AND ref=? AND to_version<=? AND state='delivered'""",
                (str(project_id), session_id, resolved, version),
            )
            repos.events.append("context.ack", {
                "session": session_id, "ref": resolved, "version": version,
            }, ref=resolved)
            return self._current(repos, project_id, session_id, resolved)
