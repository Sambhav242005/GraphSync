"""Build a typed structural index of a project's committed source."""

from hashlib import sha256
from importlib.metadata import version
from itertools import islice
from functools import cache
from pathlib import Path, PurePosixPath
from platform import python_version

from pydantic import TypeAdapter, ValidationError

from ..contracts.domain import Project, RepoPath, Snapshot
from .git_source import GitSource, TreeEntry
from .models import IndexLimits, IndexedFile, Language, SourceHistory, StructuralIndex
from .python_structure import python_records
from .tree_structure import tree_records

_PATH = TypeAdapter(RepoPath)
_STRUCTURAL_FORMAT = "graphsync-structural-4"
_LANGUAGES: dict[str, Language] = {
    ".py": "python", ".pyi": "python", ".ts": "typescript", ".mts": "typescript",
    ".cts": "typescript", ".tsx": "tsx", ".js": "javascript", ".jsx": "javascript",
    ".mjs": "javascript", ".cjs": "javascript",
}
_EXCLUDED_DIRECTORIES = {
    ".git", ".graphsync", ".next", ".venv", "__pycache__", "build", "dist", "node_modules", "vendor",
}
_SECRET_SUFFIXES = {".key", ".pem", ".p12", ".pfx", ".jks", ".kdbx"}


def _excluded(path: PurePosixPath) -> bool:
    name = path.name.casefold()
    return (
        any(part.casefold() in _EXCLUDED_DIRECTORIES for part in path.parts[:-1])
        or name == ".env" or name.startswith((".env.", "credentials.", "secrets."))
        or name in {"id_rsa", "id_ed25519", "id_ecdsa"}
        or path.suffix.casefold() in _SECRET_SUFFIXES
        or name.endswith((".min.js", ".bundle.js", ".map"))
    )


@cache
def _parser_version(language: Language) -> str:
    if language == "python":
        return f"python-ast {python_version()} / {_STRUCTURAL_FORMAT}"
    package = "tree-sitter-javascript" if language == "javascript" else "tree-sitter-typescript"
    return f"tree-sitter {version('tree-sitter')} / {package} {version(package)} / {_STRUCTURAL_FORMAT}"


class StructuralIndexer:
    """Index exact Git objects under an already-authorized project registration."""

    def __init__(self, project: Project, *, limits: IndexLimits = IndexLimits()) -> None:
        self._project_id = project.id
        self._source = GitSource(Path(project.repo_root))
        self._limits = limits

    def index(
        self, snapshot: Snapshot, paths: tuple[RepoPath, ...] = (), *, previous: StructuralIndex | None = None,
        eligible_paths: frozenset[str] | None = None, max_records: int | None = None,
    ) -> StructuralIndex:
        """Index the snapshot, optionally reusing trusted observations from the same branch."""
        self._validate_snapshot(snapshot)
        reusable = {}
        if previous is not None:
            self._validate_snapshot(previous.snapshot)
            if previous.snapshot.ref != snapshot.ref or previous.snapshot_id != previous.snapshot.id:
                raise ValueError("The preceding index must belong to the same branch")
            reusable = {file.path: file for file in previous.files}
        if len(paths) > self._limits.max_files or sum(map(len, paths)) > 8000:
            raise ValueError("Path selection exceeds the index limit")
        selected_paths = tuple(dict.fromkeys(_PATH.validate_python(path) for path in paths))
        tree = self._source.tree(snapshot.commit_sha, selected_paths, max_bytes=self._limits.max_tree_bytes)
        discovered: list[tuple[str, TreeEntry]] = []
        invalid_paths = excluded_paths = 0
        for entry in tree:
            try:
                path = _PATH.validate_python(entry.path.decode("utf-8"))
            except (UnicodeError, ValidationError):
                invalid_paths += 1
                continue
            if _excluded(PurePosixPath(path)):
                excluded_paths += 1
                continue
            if eligible_paths is None or path in eligible_paths:
                discovered.append((path, entry))

        pending: dict[str, tuple[TreeEntry, Language]] = {}
        files = {}
        record_count = 0
        bytes_remaining = self._limits.max_total_bytes
        scanned = discovered[:self._limits.max_files]
        for path, entry in scanned:
            language = _LANGUAGES.get(PurePosixPath(path).suffix.casefold())
            if language is None or entry.mode not in {b"100644", b"100755"}:
                files[path] = IndexedFile(path=path, git_oid=entry.oid, size_bytes=entry.size, state="unsupported")
            elif entry.size is None:
                files[path] = IndexedFile(path=path, git_oid=entry.oid, language=language, state="unavailable")
            elif entry.size > min(self._limits.max_file_bytes, bytes_remaining):
                files[path] = IndexedFile(
                    path=path, git_oid=entry.oid, size_bytes=entry.size, language=language, state="file_limit",
                )
            else:
                bytes_remaining -= entry.size
                cached = reusable.get(path)
                if cached is not None and (
                    cached.git_oid == entry.oid and cached.size_bytes == entry.size and cached.language == language
                    and cached.parser_version == _parser_version(language) and cached.state in {"indexed", "parse_error"}
                    and len(cached.records) <= self._limits.max_records_per_file
                ):
                    files[path] = cached
                    record_count += len(cached.records)
                    if max_records is not None and record_count > max_records:
                        raise ValueError("Structural record budget exhausted")
                else:
                    pending[path] = (entry, language)

        blobs = self._source.blobs(entry for entry, _ in pending.values())
        for path, (entry, language) in pending.items():
            files[path] = self._parse(path, entry, language, blobs[entry.oid])
            record_count += len(files[path].records)
            if max_records is not None and record_count > max_records:
                raise ValueError("Structural record budget exhausted")
        indexed_files = tuple(files[path] for path, _ in scanned)
        return StructuralIndex(
            snapshot_id=snapshot.id,
            snapshot=snapshot,
            files=indexed_files,
            spans=tuple(record.span for file in indexed_files for record in file.records),
            unsupported_paths=tuple(file.path for file in indexed_files if file.state == "unsupported"),
            omitted_paths=len(discovered) - len(scanned),
            excluded_paths=excluded_paths,
            invalid_paths=invalid_paths,
        )

    def history(self, snapshot: Snapshot, path: RepoPath, *, limit: int = 20) -> SourceHistory:
        """Read a bounded Git log for one literal path at the snapshot. Renames are omitted."""
        self._validate_snapshot(snapshot)
        path = _PATH.validate_python(path)
        if not 1 <= limit <= 100 or len(path) > 8000 or _excluded(PurePosixPath(path)):
            raise ValueError("History request exceeds the index scope")
        commits, shallow = self._source.history(snapshot.commit_sha, path, limit=limit + 1)
        return SourceHistory(snapshot=snapshot, path=path, commits=commits[:limit],
                             truncated=len(commits) > limit, shallow=shallow)

    def _validate_snapshot(self, snapshot: Snapshot) -> None:
        if snapshot.project_id != self._project_id:
            raise ValueError("The snapshot is outside the indexer's project scope")
        if snapshot.state == "unavailable":
            raise ValueError("The snapshot is unavailable")
        if snapshot.overlay_hash is not None:
            raise ValueError("Dirty overlay indexing requires a captured overlay")

    def _parse(self, path: str, entry: TreeEntry, language: Language, source: bytes) -> IndexedFile:
        limit = self._limits.max_records_per_file
        records = ()
        try:
            parsed = python_records(source, path) if language == "python" else tree_records(source, path, language)
            records = tuple(islice(parsed, limit + 1))
            state = "record_limit" if len(records) > limit else "indexed"
        except (SyntaxError, UnicodeError, RecursionError, ValueError):
            state = "parse_error"
        return IndexedFile(
            path=path, git_oid=entry.oid, size_bytes=entry.size, content_hash=sha256(source).hexdigest(),
            language=language, parser_version=_parser_version(language), state=state, records=records[:limit],
        )
