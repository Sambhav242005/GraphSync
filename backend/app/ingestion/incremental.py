"""Branch-scoped structural updates with bounded import invalidation."""

from collections import defaultdict, deque
from itertools import islice
from pathlib import PurePosixPath
from posixpath import normpath
from uuid import UUID

from pydantic import ValidationError

from ..contracts.domain import Contract, RepoPath, Snapshot
from .git_source import GitSourceError, TreeChange
from .indexer import StructuralIndexer, _PATH, _excluded
from .models import IndexedFile, StructuralIndex

_MAX_IMPORTS = 16_384
_JS_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mts", ".mjs", ".cts", ".cjs")


class StaleIndexError(ValueError):
    """The requested revision no longer matches the live branch."""


class RenamedPath(Contract):
    former_path: RepoPath
    path: RepoPath


class IndexChanges(Contract):
    added_paths: tuple[RepoPath, ...] = ()
    modified_paths: tuple[RepoPath, ...] = ()
    deleted_paths: tuple[RepoPath, ...] = ()
    renamed_paths: tuple[RenamedPath, ...] = ()
    affected_paths: tuple[RepoPath, ...] = ()
    reused_paths: tuple[RepoPath, ...] = ()
    dependency_scan_limited: bool = False

    @property
    def changed_paths(self) -> tuple[RepoPath, ...]:
        return tuple(sorted((*self.added_paths, *self.modified_paths, *(item.path for item in self.renamed_paths))))

    @property
    def tombstones(self) -> tuple[RepoPath, ...]:
        return tuple(sorted((*self.deleted_paths, *(item.former_path for item in self.renamed_paths))))


class IndexUpdate(Contract):
    index: StructuralIndex
    previous_snapshot_id: UUID | None = None
    changes: IndexChanges


class IncrementalIndexer(StructuralIndexer):
    """Prepare current-branch updates. Publication must recheck freshness."""

    def assert_current(self, snapshot: Snapshot) -> None:
        self._validate_snapshot(snapshot)
        try:
            actual = self._source.ref_head(snapshot.ref)
        except GitSourceError:
            raise StaleIndexError("The requested branch head is unavailable") from None
        if actual != snapshot.commit_sha:
            raise StaleIndexError("The branch moved after the indexing job was scheduled")

    def prepare(self, snapshot: Snapshot, *, previous: StructuralIndex | None = None) -> IndexUpdate:
        """Build a complete bounded index and delta from trusted prior observations."""
        self.assert_current(snapshot)
        current = self.index(snapshot, previous=previous)
        if previous is None:
            changes = IndexChanges(
                added_paths=tuple(sorted(file.path for file in current.files)),
                dependency_scan_limited=_limited(current),
            )
        else:
            raw = self._source.changes(previous.snapshot.commit_sha, snapshot.commit_sha,
                                       max_bytes=self._limits.max_tree_bytes)
            changes = _changes(raw, previous, current)
        self.assert_current(snapshot)
        return IndexUpdate(
            index=current, previous_snapshot_id=previous.snapshot_id if previous else None, changes=changes,
        )


def _visible_path(raw: bytes | None) -> RepoPath | None:
    if raw is None:
        return None
    try:
        path = _PATH.validate_python(raw.decode("utf-8"))
    except (UnicodeError, ValidationError):
        return None
    return None if _excluded(PurePosixPath(path)) else path


def _limited(index: StructuralIndex) -> bool:
    return bool(index.omitted_paths or index.invalid_paths or any(
        file.state in {"record_limit", "file_limit", "unavailable", "parse_error"} for file in index.files
    ))


def _changes(raw: tuple[TreeChange, ...], previous: StructuralIndex, current: StructuralIndex) -> IndexChanges:
    added, modified, deleted = set(), set(), set()
    renamed = []
    for item in raw:
        path = _visible_path(item.path)
        former = _visible_path(item.former_path)
        if item.status == "R":
            if former and path:
                renamed.append(RenamedPath(former_path=former, path=path))
            elif former:
                deleted.add(former)
            elif path:
                added.add(path)
        elif path is not None:
            if item.status == "A":
                added.add(path)
            elif item.status == "D":
                deleted.add(path)
            else:
                modified.add(path)
    initial = added | modified | deleted | {path for item in renamed for path in (item.path, item.former_path)}
    affected, capped = _affected(initial, previous, current)
    prior = {file.path: file for file in previous.files}
    return IndexChanges(
        added_paths=tuple(sorted(added)),
        modified_paths=tuple(sorted(modified)),
        deleted_paths=tuple(sorted(deleted)),
        renamed_paths=tuple(sorted(renamed, key=lambda item: (item.former_path, item.path))),
        affected_paths=affected,
        reused_paths=tuple(sorted(file.path for file in current.files if prior.get(file.path) is file)),
        dependency_scan_limited=capped or _limited(previous) or _limited(current),
    )


def _affected(
    changed: set[str], previous: StructuralIndex, current: StructuralIndex,
) -> tuple[tuple[RepoPath, ...], bool]:
    if not changed:
        return (), False
    files = {(file.path, file.git_oid): file for index in (current, previous) for file in index.files}
    paths = {file.path for file in files.values() if file.language is not None} | changed
    importers: dict[str, set[str]] = defaultdict(set)
    imports = (
        (file, item.target) for file in files.values() for item in file.records
        if item.kind == "import" and item.target is not None
    )
    capped = False
    for number, (file, target) in enumerate(islice(imports, _MAX_IMPORTS + 1)):
        if number == _MAX_IMPORTS:
            capped = True
            break
        for dependency in local_import_candidates(file, target) & paths:
            importers[dependency].add(file.path)

    visited = set(changed)
    pending = deque(sorted(changed))
    while pending:
        new = importers[pending.popleft()] - visited
        visited.update(new)
        pending.extend(sorted(new))
    surviving = {file.path for file in current.files}
    return tuple(sorted((visited - changed) & surviving)), capped


def local_import_candidates(file: IndexedFile, target: str) -> set[str]:
    if not 0 < len(target) <= 256:
        return set()
    parent = PurePosixPath(file.path).parent
    if file.language == "python":
        module = target.lstrip(".")
        level = len(target) - len(module)
        segments = module.split(".")
        if len(segments) > 24 or not all(segment.isidentifier() or segment == "*" for segment in segments):
            return set()
        if level:
            for _ in range(level - 1):
                if parent == parent.parent:
                    return set()
                parent = parent.parent
            roots = (parent,)
        else:
            roots = (*PurePosixPath(file.path).parents[:8], PurePosixPath("."))
        modules = [root.joinpath(*segments[:size]) for root in roots
                   for size in range(1, len(segments) + 1) if segments[size - 1] != "*"]
        return {
            item
            for module_path in modules
            for suffix in (".py", ".pyi")
            for item in (module_path.as_posix() + suffix, (module_path / ("__init__" + suffix)).as_posix())
        }
    if not target.startswith(("./", "../")) or "\\" in target:
        return set()
    path = normpath((parent / target).as_posix())
    if path == ".." or path.startswith("../"):
        return set()
    module_path = PurePosixPath(path)
    if module_path.suffix in _JS_SUFFIXES:
        return {module_path.with_suffix(suffix).as_posix() for suffix in _JS_SUFFIXES}
    return {path, *(path + suffix for suffix in _JS_SUFFIXES), *(f"{path}/index{suffix}" for suffix in _JS_SUFFIXES)}
