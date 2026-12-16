"""Single-statement SELECT against disposable, approved snapshot projections."""

from contextlib import closing
import json
import math
import re
import sqlite3
from time import monotonic

from pydantic import Field

from app.contracts.domain import Contract, Snapshot
from app.projects.service import ProjectError

from .architecture import ArchitectureService
from .decisions import effective
from .graph_types import IndexGraphRequest

TABLES = frozenset(("symbols", "links", "features", "facts"))
FUNCTIONS = frozenset(("count", "length", "lower", "upper", "trim", "like", "coalesce", "ifnull",
                       "sum", "avg", "min", "max", "round", "substr", "abs", "instr"))
Cell = int | float | str | None


class ReadQuery(IndexGraphRequest):
    sql: str = Field(min_length=1, max_length=2048, repr=False)


class QueryResult(Contract):
    scope: Snapshot
    columns: tuple[str, ...]
    rows: tuple[tuple[Cell, ...], ...]
    truncated: bool


def _authorize(action, table, detail, database, via):
    if via is None:
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ and database in ("main", None) and table in TABLES:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and detail in FUNCTIONS:
            return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _project(db, graph, units, facts):
    db.executescript("""
        PRAGMA temp_store=MEMORY;
        PRAGMA trusted_schema=OFF;
        CREATE TABLE symbols(id, kind, name, path, line, evidence_id);
        CREATE TABLE links(source_id, target_id, kind, name, resolution, evidence_id);
        CREATE TABLE features(path, feature, summary, status, digest, evidence_id);
        CREATE TABLE facts(layer, predicate, topic, details, status, visibility, evidence_id);
    """)
    db.executemany("INSERT INTO symbols VALUES (?,?,?,?,?,?)", (
        (str(n.id), n.kind, n.name, n.path, n.evidence.span.start_line, str(n.evidence.id))
        for n in graph.nodes if n.evidence and n.evidence.span))
    db.executemany("INSERT INTO links VALUES (?,?,?,?,?,?)", (
        (str(e.source_id), str(e.target_id) if e.target_id else None, e.kind, e.name, e.resolution,
         str(e.evidence.id)) for e in graph.edges))
    db.executemany("INSERT INTO features VALUES (?,?,?,?,?,?)", (
        (u.path, u.feature, u.summary, u.status, u.digest, str(u.evidence_ids[0])) for u in units.values()))
    db.executemany("INSERT INTO facts VALUES (?,?,?,?,?,?,?)", (
        (f.layer, f.predicate, f.topic, f.text, str(f.status), f.visibility, str(f.evidence_id))
        for f in facts))
    db.commit()


def _read(db, sql, scope):
    db.execute("PRAGMA query_only=ON")
    for category, limit in (
        (sqlite3.SQLITE_LIMIT_LENGTH, 65536), (sqlite3.SQLITE_LIMIT_SQL_LENGTH, 8192),
        (sqlite3.SQLITE_LIMIT_COLUMN, 20), (sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 32),
        (sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 4), (sqlite3.SQLITE_LIMIT_FUNCTION_ARG, 6),
        (sqlite3.SQLITE_LIMIT_LIKE_PATTERN_LENGTH, 160), (sqlite3.SQLITE_LIMIT_ATTACHED, 0),
        (sqlite3.SQLITE_LIMIT_VDBE_OP, 5000),
    ):
        db.setlimit(category, limit)
    deadline, budget = monotonic() + 0.15, 500

    def stop():
        nonlocal budget
        budget -= 1
        return int(budget <= 0 or monotonic() > deadline)

    db.set_authorizer(_authorize)
    db.set_progress_handler(stop, 100)
    cursor = db.execute(sql)
    columns = tuple(item[0] for item in cursor.description)
    size = len(json.dumps(columns).encode())
    rows, truncated = [], False
    for row in cursor:
        if any(isinstance(c, bytes) or (isinstance(c, float) and not math.isfinite(c)) for c in row):
            raise ValueError("Only finite scalar results are supported")
        size += len(json.dumps(row, ensure_ascii=False).encode())
        if len(rows) >= 100 or size > 65536:
            truncated = True
            break
        rows.append(row)
    return QueryResult(scope=scope, columns=columns, rows=rows, truncated=truncated)


class QueryService:
    def __init__(self, db):
        self.db = db
        self.architecture = ArchitectureService(db)

    def query(self, project, command):
        if not re.match(r"^\s*select\b", command.sql, re.IGNORECASE | re.ASCII):
            raise ProjectError("query_denied", "Enter one read-only SELECT statement.", status=403)
        graph, units = self.architecture._materialize(project, command)
        with self.db.read(project) as repos:
            snapshot = effective(repos, graph.scope)
        # This connection never opens or attaches the application database. It has
        # no raw notes, original code, credentials, or records from a different ref.
        with closing(sqlite3.connect(":memory:", cached_statements=0)) as scratch:
            _project(scratch, graph, units, snapshot.facts)
            try:
                result = _read(scratch, command.sql, graph.scope)
            except (sqlite3.Error, MemoryError, OverflowError, ValueError):
                raise ProjectError("query_denied",
                    "Use a bounded SELECT on symbols, links, features or facts. Check column names and query size.",
                    status=403) from None
        with self.db.read(project) as repos:
            self.architecture.graph._scope(repos, command)
            if effective(repos, graph.scope).revision != snapshot.revision:
                raise ProjectError("snapshot_changed", "Facts changed while querying. Run the query again.")
        return result
