"""Bounded, read-only Git history and local overlay capture."""

from dataclasses import dataclass
from difflib import unified_diff
from hashlib import sha256
import os
from pathlib import Path, PurePosixPath
import stat

from pydantic import TypeAdapter, ValidationError

from app.capabilities.policy import ScopedPath
from app.cognition.redaction import redact_excerpt
from app.ingestion.git_source import GitSource, GitSourceError
from app.ingestion.indexer import _excluded
from app.projects.models import BranchHead
from app.projects.service import ProjectError

from .history_types import CommitEntry

_MAX_FILE = 65_536
_MAX_PATHS = 128
_PATH = TypeAdapter(ScopedPath)


def safe_path(encoded: bytes) -> str | None:
    try:
        name = _PATH.validate_python(encoded.decode("utf-8"))
    except (UnicodeError, ValidationError):
        return None
    if _excluded(PurePosixPath(name)) or redact_excerpt(name)[1]:
        return None
    return name


def _display(raw: bytes, maximum: int = 240) -> str:
    decoded = raw.decode("utf-8", errors="replace")
    return " ".join(redact_excerpt(decoded)[0].split())[:maximum]


def _local_bytes(root: Path, name: str) -> tuple[bytes | None, bool]:
    """Read only an ordinary file still inside its registered worktree."""
    path = root / name
    if not path.parent.resolve().is_relative_to(root):
        return None, True
    try:
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or path.resolve() != path or st.st_size > _MAX_FILE:
            return None, True
        with path.open("rb") as source:
            opened = os.fstat(source.fileno())
            if not os.path.samestat(st, opened):
                return None, True
            data = source.read(_MAX_FILE + 1)
            after = path.lstat()
            if not os.path.samestat(st, after) or after.st_mtime_ns != st.st_mtime_ns or len(data) != st.st_size:
                raise ProjectError("worktree_moved", "The worktree changed during inspection.")
        return data, False
    except FileNotFoundError:
        return None, False


@dataclass(frozen=True)
class Captured:
    digest: str
    files: dict[str, bytes | None]
    truncated: bool


class HistoryGit(GitSource):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.root = root.resolve(strict=True)

    def branches(self) -> tuple[BranchHead, ...]:
        raw = self._read(("for-each-ref", "--count=257", "--format=%(refname)%00%(objectname)", "refs/heads/"),
                         max_bytes=131_072)
        return tuple(BranchHead(ref=name.decode(), commit_sha=sha.decode())
                     for name, sha in (row.split(b"\0") for row in raw.splitlines()))

    def assert_reachable(self, ref: str, commit: str) -> None:
        head = self.ref_head(ref)
        if head != commit:
            try:
                ancestor = self._read(("merge-base", commit, head), max_bytes=256).decode().strip()
            except GitSourceError:
                ancestor = None
            if ancestor != commit:
                raise ProjectError("revision_outside_branch", "This commit is outside the selected branch.", status=404)

    def log(self, commit: str, branches: tuple[BranchHead, ...], limit: int = 80) -> tuple[CommitEntry, ...]:
        # NUL fields preserve names containing tabs or newlines. Git commit objects cannot contain NUL.
        raw = self._read(("log", "--no-show-signature", "--no-notes", "--no-decorate", "--topo-order",
                          f"--max-count={limit}", "-z", "--format=%H%x00%P%x00%an%x00%aI%x00%s", commit, "--"),
                         max_bytes=256 * 1024)
        fields = raw.removesuffix(b"\0").split(b"\0")
        if len(fields) % 5:
            raise GitSourceError("Invalid history records")
        result = []
        for i in range(0, len(fields), 5):
            sha, parents, author, timestamp, subject = fields[i:i + 5]
            value = sha.decode("ascii")
            result.append(CommitEntry(sha=value, parents=parents.decode("ascii").split(), author=_display(author),
                                      timestamp=timestamp.decode("ascii"), subject=_display(subject),
                                      refs=tuple(b.ref for b in branches if b.commit_sha == value)))
        return tuple(result)

    def checkout_ref(self) -> str | None:
        raw = self._read(("rev-parse", "--symbolic-full-name", "HEAD"), max_bytes=8192)
        name = raw.decode().strip()
        return name if name.startswith("refs/heads/") else None

    def capture(self, ref: str, head: str) -> Captured | None:
        if self.checkout_ref() != ref or self.ref_head(ref) != head:
            raise ProjectError("worktree_moved", "The worktree branch moved.")
        # git status/diff-files can run configured clean filters. Refuse these repos for local capture.
        configured = self._read(("config", "--name-only", "--list"), max_bytes=262_144)
        if any(k.startswith(b"filter.") and k.endswith((b".process", b".smudge", b".clean"))
               for k in configured.lower().splitlines()):
            raise ProjectError("worktree_filter_unavailable", "Worktree inspection requires a checkout without external Git filters.")
        raw = self._read(("-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false", "-c", "submodule.recurse=false",
                          "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all",
                          "--ignore-submodules=all"), max_bytes=2_000_000)
        files = {}
        digest = sha256()
        truncated = False
        for entry in sorted(raw.split(b"\0")):
            if not entry:
                continue
            name = safe_path(entry[3:])
            if not name:
                continue
            if len(files) >= _MAX_PATHS:
                truncated = True
                break
            data, skipped = _local_bytes(self.root, name)
            if skipped:
                truncated = True
                continue
            digest.update(len(entry).to_bytes(4, "big") + entry)
            digest.update(sha256(data).digest() if data is not None else b"deleted")
            files[name] = data
        return Captured(digest.hexdigest(), files, truncated) if files or truncated else None

    def paths_changed(self, commit: str, parent: str | None) -> tuple[tuple[str, ...], bool]:
        revisions = (parent, commit) if parent else ("--root", commit)
        raw = self._read(("diff-tree", "--no-commit-id", "-r", "-z", "--name-only", "--no-renames",
                          "--no-ext-diff", "--no-textconv", *revisions, "--"), max_bytes=2_000_000)
        paths = tuple(name for field in raw.split(b"\0") if field and (name := safe_path(field)))
        return paths[:_MAX_PATHS], len(paths) > _MAX_PATHS

    def file_bytes(self, commit: str | None, paths: tuple[str, ...]) -> tuple[dict[str, bytes], bool]:
        if commit is None or not paths:
            return {}, False
        requested = set(paths)
        tree = self.tree(commit, paths, max_bytes=2_000_000)
        selected = [entry for entry in tree if safe_path(entry.path) in requested
                    and entry.mode in {b"100644", b"100755"} and entry.size is not None and entry.size <= _MAX_FILE]
        blobs = self.blobs(selected)
        return {entry.path.decode(): blobs[entry.oid] for entry in selected}, len(selected) < len(tree)


def diff_patch(before: dict[str, bytes], after: dict[str, bytes | None], paths: tuple[str, ...]) -> tuple[str, bool]:
    parts = []
    remaining = 32_768
    truncated = False
    for path in paths:
        old, new = before.get(path), after.get(path)
        try:
            a, b = (redact_excerpt((data or b"").decode("utf-8"))[0] for data in (old, new))
            if "\0" in a or "\0" in b:
                raise UnicodeError
        except UnicodeError:
            truncated = True
            continue
        # Append a line ending for display only; Git blobs remain unchanged.
        diff = unified_diff(a.splitlines(), b.splitlines(), f"a/{path}" if old is not None else "/dev/null",
                            f"b/{path}" if new is not None else "/dev/null", lineterm="")
        for line in diff:
            output = line + "\n"
            if len(output) > remaining:
                parts.append(output[:remaining])
                return "".join(parts), True
            parts.append(output)
            remaining -= len(output)
    return "".join(parts), truncated

