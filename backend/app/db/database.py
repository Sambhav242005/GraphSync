"""SQLite connection, migrations, and project-scoped units of work."""

from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
from uuid import UUID

from .repositories import UnitOfWork

MIGRATION_ROOT = Path(__file__).with_name("migrations")
MIGRATIONS = (
    MIGRATION_ROOT / "001_foundation.sql",
    MIGRATION_ROOT / "002_workspace.sql",
    MIGRATION_ROOT / "003_projects.sql",
    MIGRATION_ROOT / "004_merge_candidates.sql",
    MIGRATION_ROOT / "005_knowledge_intake.sql",
    MIGRATION_ROOT / "006_capability_audit.sql",
    MIGRATION_ROOT / "007_extraction_results.sql",
    MIGRATION_ROOT / "008_project_skills.sql",
    MIGRATION_ROOT / "009_local_proposals.sql",
    MIGRATION_ROOT / "010_task_harness.sql",
    MIGRATION_ROOT / "011_workers.sql",
    MIGRATION_ROOT / "012_architecture.sql",
    MIGRATION_ROOT / "013_worker_contexts.sql",
    MIGRATION_ROOT / "014_verification.sql",
)


def _statements(path: Path) -> Iterator[str]:
    statement = ""
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            yield statement
            statement = ""
    if statement.strip():
        raise ValueError(f"Incomplete SQLite migration: {path.name}")


class Database:
    def __init__(self, path: Path, *, busy_timeout_ms: int = 5_000) -> None:
        self.path = Path(path)
        if busy_timeout_ms < 0:
            raise ValueError("Busy timeout must be nonnegative")
        self._timeout = busy_timeout_ms / 1_000

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=self._timeout, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def migrate(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection, connection:
            if connection.execute("PRAGMA journal_mode = WAL").fetchone()[0] != "wal":
                raise RuntimeError("GraphSync storage requires SQLite WAL")
            connection.execute("BEGIN IMMEDIATE")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version > len(MIGRATIONS):
                raise RuntimeError(f"Unsupported SQLite schema version: {version}")
            for next_version, migration in enumerate(MIGRATIONS[version:], start=version + 1):
                for statement in _statements(migration):
                    connection.execute(statement)
                connection.execute(f"PRAGMA user_version = {next_version}")

    @contextmanager
    def transaction(self, project_id: UUID) -> Iterator[UnitOfWork]:
        """Serialize writes and commit rows and outbox events atomically."""
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            yield UnitOfWork(connection, project_id)

    @contextmanager
    def read(self, project_id: UUID) -> Iterator[UnitOfWork]:
        """Pin a read-side snapshot across multiple repository queries."""
        with closing(self._connect()) as connection, connection:
            connection.execute("PRAGMA query_only = ON")
            connection.execute("BEGIN")
            yield UnitOfWork(connection, project_id)
