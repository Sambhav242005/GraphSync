"""Operator model metadata and the server-side-only hosted API key store."""

from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import stat
from uuid import UUID

from pydantic import SecretStr

from app.contracts.domain import Contract, Positive, UtcTimestamp

from .database import Database

# Operator settings are global, not project-scoped. ProjectService.projects() uses
# the same sentinel for cross-project reads.
_GLOBAL_SCOPE = UUID(int=0)
_KEY_MIN = 8
_KEY_MAX = 512


class SecretStoreError(ValueError):
    """The key file is missing, malformed, or not private enough to use."""


class OperatorSettings(Contract):
    """Non-secret metadata only; an API key is never a column or a row value."""

    provider: str | None = None
    base_url: str | None = None
    model: str | None = None
    key_hint: str | None = None
    updated_at: UtcTimestamp | None = None
    version: Positive = 1


class OperatorSettingsStore:
    """Reads and writes the singleton metadata row through a Database transaction."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def get(self) -> OperatorSettings:
        try:
            with self._database.read(_GLOBAL_SCOPE) as repos:
                row = repos.connection.execute(
                    """SELECT provider, base_url, model, key_hint, updated_at, version
                       FROM operator_settings WHERE id = 1"""
                ).fetchone()
        except sqlite3.Error as error:
            raise SecretStoreError("operator_settings_unavailable") from error
        if row is None:
            return OperatorSettings(version=1)
        return OperatorSettings(
            provider=row["provider"], base_url=row["base_url"], model=row["model"],
            key_hint=row["key_hint"], updated_at=row["updated_at"], version=row["version"],
        )

    def save(self, *, provider: str, base_url: str, model: str, key_hint: str) -> OperatorSettings:
        if not all(isinstance(value, str) and 0 < len(value) <= 256 for value in (provider, base_url, model, key_hint)):
            raise SecretStoreError("operator_settings_invalid")
        updated_at = datetime.now(timezone.utc)
        try:
            with self._database.transaction(_GLOBAL_SCOPE) as repos:
                current = repos.connection.execute(
                    "SELECT version FROM operator_settings WHERE id = 1"
                ).fetchone()
                version = (current["version"] if current is not None else 0) + 1
                if current is None:
                    repos.connection.execute(
                        """INSERT INTO operator_settings
                               (id, provider, base_url, model, key_hint, updated_at, version)
                           VALUES (1, :provider, :base_url, :model, :key_hint, :updated_at, :version)""",
                        {
                            "provider": provider, "base_url": base_url, "model": model,
                            "key_hint": key_hint, "updated_at": updated_at.isoformat(), "version": version,
                        },
                    )
                else:
                    repos.connection.execute(
                        """UPDATE operator_settings
                           SET provider = :provider, base_url = :base_url, model = :model,
                               key_hint = :key_hint, updated_at = :updated_at, version = :version
                           WHERE id = 1 AND version = :expected""",
                        {
                            "provider": provider, "base_url": base_url, "model": model,
                            "key_hint": key_hint, "updated_at": updated_at.isoformat(),
                            "version": version, "expected": version - 1,
                        },
                    )
        except sqlite3.Error as error:
            raise SecretStoreError("operator_settings_unavailable") from error
        return OperatorSettings(
            provider=provider, base_url=base_url, model=model, key_hint=key_hint,
            updated_at=updated_at, version=version,
        )

    def clear(self) -> OperatorSettings:
        try:
            with self._database.transaction(_GLOBAL_SCOPE) as repos:
                repos.connection.execute("DELETE FROM operator_settings WHERE id = 1")
        except sqlite3.Error as error:
            raise SecretStoreError("operator_settings_unavailable") from error
        return OperatorSettings(version=1)


class SecretStore:
    """Keeps the hosted API key in a restricted file next to the database.

    The key is returned only as a SecretStr for in-process provider construction.
    Public settings views expose only ``key_hint`` (the last four characters).
    """

    def __init__(self, database_path: Path) -> None:
        path = Path(database_path)
        if not path.name:
            raise SecretStoreError("key_store_path_invalid")
        self.path = Path(str(path) + ".key")

    @staticmethod
    def validate_key(key: object) -> str:
        if not isinstance(key, str) or not _KEY_MIN <= len(key) <= _KEY_MAX:
            raise SecretStoreError("provider_key_invalid")
        if any(not 33 <= ord(character) <= 126 for character in key):
            raise SecretStoreError("provider_key_invalid")
        return key

    @staticmethod
    def hint(key: str) -> str:
        """Last four characters only, and never the whole key."""
        return SecretStore.validate_key(key)[-4:]

    @property
    def configured(self) -> bool:
        try:
            return self.read() is not None
        except SecretStoreError:
            return False

    def _check_private(self) -> None:
        if os.name != "posix" or not self.path.exists():
            return
        mode = stat.S_IMODE(self.path.stat().st_mode)
        if mode & 0o077:
            raise SecretStoreError("key_store_permissions")

    def read(self) -> SecretStr | None:
        if not self.path.exists():
            return None
        self._check_private()
        try:
            raw = self.path.read_bytes()
            key = raw.decode("ascii")
        except (OSError, UnicodeError) as error:
            raise SecretStoreError("key_store_unreadable") from error
        return SecretStr(self.validate_key(key))

    def write(self, key: object) -> str:
        value = self.validate_key(key)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        try:
            with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
                stream.write(value.encode("ascii"))
                stream.flush()
                os.fsync(stream.fileno())
            if os.name == "posix":
                os.chmod(temporary, 0o600)
            os.replace(temporary, self.path)
        except OSError as error:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            raise SecretStoreError("key_store_unwritable") from error
        if os.name == "posix":
            os.chmod(self.path, 0o600)
            self._check_private()
        return value[-4:]

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)
