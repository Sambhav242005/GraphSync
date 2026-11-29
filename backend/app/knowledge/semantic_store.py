"""Project-scoped semantic revisions, immutable model results and review history."""

import json
import sqlite3
from uuid import UUID

from app.cognition.redaction import redact_excerpt


from .history_types import MapHistoryEntry, MapHistoryView, MapItem, MapView, ReviewMapItem


class SemanticStore:
    def __init__(self, connection: sqlite3.Connection, project_id: UUID) -> None:
        self.db = connection
        self.project = str(project_id)

    def watch(self, ref: str, head: str, worktree: str, overlay: str) -> int:
        row = self.db.execute(
            "SELECT head,worktree_id,overlay,generation FROM knowledge_watches WHERE project_id=? AND ref=?",
            (self.project, ref),
        ).fetchone()
        if row and (row["head"], row["worktree_id"], row["overlay"]) == (head, worktree, overlay):
            return row["generation"]
        generation = (row["generation"] + 1) if row else int(bool(overlay))
        self.db.execute(
            """INSERT INTO knowledge_watches(project_id,ref,head,worktree_id,overlay,generation)
               VALUES(?,?,?,?,?,?) ON CONFLICT(project_id,ref) DO UPDATE SET head=excluded.head,
               worktree_id=excluded.worktree_id,overlay=excluded.overlay,generation=excluded.generation""",
            (self.project, ref, head, worktree, overlay, generation),
        )
        return generation

    def cached(self, ref: str, key: str) -> tuple[MapItem, ...] | None:
        row = self.db.execute(
            "SELECT packet_json FROM knowledge_packet_cache WHERE project_id=? AND ref=? AND cache_key=?",
            (self.project, ref, key),
        ).fetchone()
        return tuple(MapItem.model_validate(i) for i in json.loads(row[0])) if row else None

    def cache(self, ref: str, key: str, items: tuple[MapItem, ...]) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO knowledge_packet_cache(project_id,ref,cache_key,packet_json) VALUES(?,?,?,?)",
            (self.project, ref, key, json.dumps([i.model_dump(mode="json") for i in items])),
        )

    def read(self, ref: str, commit: str, overlay: str | None, generation: int = 0) -> MapView | None:
        args = (self.project, ref, commit, overlay or "", generation)
        row = self.db.execute(
            "SELECT view_json FROM knowledge_maps WHERE project_id=? AND ref=? AND commit_sha=? AND overlay=? AND generation=?",
            args,
        ).fetchone()
        if row is None:
            return None
        view = MapView.model_validate_json(row[0])
        updated = {}
        for review in self.db.execute(
            """SELECT item_id,item_json FROM knowledge_reviews WHERE project_id=? AND ref=? AND commit_sha=?
               AND overlay=? AND generation=? ORDER BY sequence""", args,
        ):
            updated[review[0]] = MapItem.model_validate_json(review[1])
        return view.model_copy(update={"items": tuple(updated.get(i.id, i) for i in view.items)}) if updated else view

    def save(self, view: MapView) -> None:
        # Retrying a partial revision can add inference. Never overwrite a completed generation.
        self.db.execute(
            """INSERT INTO knowledge_maps(project_id,ref,commit_sha,overlay,generation,view_json) VALUES(?,?,?,?,?,?)
               ON CONFLICT(project_id,ref,commit_sha,overlay,generation) DO UPDATE SET view_json=excluded.view_json
               WHERE json_extract(knowledge_maps.view_json,'$.state') IN ('partial','failed')""",
            (self.project, view.ref, view.commit, view.overlay or "", view.generation, view.model_dump_json()),
        )

    def review(self, request: ReviewMapItem, generation: int) -> MapItem:
        from app.projects.service import ProjectError

        view = self.read(request.ref, request.commit, request.overlay, generation)
        original = next((i for i in view.items if i.id == request.id), None) if view else None
        if original is None:
            raise ProjectError("map_item_missing", "Item is absent at this revision.", status=404)
        if original.version != request.expected_version:
            raise ProjectError("review_stale", "This item has a newer review.")
        description = request.description.strip() if request.description else original.description
        if not description or redact_excerpt(description)[1]:
            raise ProjectError("invalid_description", "Use a nonempty description without credentials.", status=422)
        item = original.model_copy(update={"description": description, "version": original.version + 1, "status": request.status})
        self.db.execute(
            """INSERT INTO knowledge_reviews(project_id,ref,commit_sha,overlay,generation,item_id,version,item_json)
               VALUES(?,?,?,?,?,?,?,?)""",
            (self.project, request.ref, request.commit, request.overlay or "", generation, item.id, item.version,
             item.model_dump_json()),
        )
        return item

    def history(self, ref: str, item_id: str) -> MapHistoryView:
        rows = self.db.execute(
            """SELECT commit_sha,overlay,item FROM (
                 SELECT m.rowid AS revision, 0 AS version, m.commit_sha,m.overlay,j.value AS item
                 FROM knowledge_maps m, json_each(m.view_json,'$.items') j
                 WHERE m.project_id=? AND m.ref=? AND json_extract(j.value,'$.id')=?
                 UNION ALL
                 SELECT m.rowid,r.version,r.commit_sha,r.overlay,r.item_json FROM knowledge_reviews r
                 JOIN knowledge_maps m USING(project_id,ref,commit_sha,overlay,generation)
                 WHERE r.project_id=? AND r.ref=? AND r.item_id=?
               ) ORDER BY revision DESC, version DESC LIMIT 50""", (self.project, ref, item_id) * 2,
        )
        return MapHistoryView(entries=tuple(MapHistoryEntry(commit=r[0], overlay=r[1] or None,
                                                            item=MapItem.model_validate_json(r[2])) for r in rows))


