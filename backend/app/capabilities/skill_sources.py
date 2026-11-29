"""Read bounded SKILL.md collections from an operator's folder or a public Git snapshot."""

import hashlib
from itertools import islice
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from typing import Literal
from uuid import UUID

from pydantic import TypeAdapter

from app.capabilities.policy import protect_path
from app.cognition.redaction import redact_excerpt
from app.contracts.domain import BranchRef, ContentHash, Contract, RepoPath
from app.ingestion.git_source import GitSource, GitSourceError
from app.projects.clone import CloneError, _clone, _github_identity
from app.projects.service import ProjectError

MAX_SKILL_BYTES = 16_384
MAX_ENTRIES = 40
MAX_TREE_BYTES = 262_144
_MAX_WALK_ENTRIES = 4096
_PROTECTED_DIRS = {"node_modules", "vendor", ".venv", "__pycache__", ".graphsync", "secret", "private", "credential"}


class SourceFile(Contract):
    path: RepoPath
    content_hash: ContentHash
    text: str
    redacted: bool


class SourceManifest(Contract):
    files: tuple[SourceFile, ...] = ()
    truncated: bool = False


class SkillSourceView(Contract):
    id: UUID
    kind: Literal["folder", "github"]
    location: str
    branch: str
    subfolder: str
    revision: str
    version: int
    available: bool
    issue: str | None = None


def source_file(path: str, content: bytes) -> SourceFile | None:
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if "\0" in text or len(content) > MAX_SKILL_BYTES:
        return None
    redacted, ranges = redact_excerpt(text)
    return SourceFile(path=path, text=redacted, content_hash=hashlib.sha256(content).hexdigest(), redacted=bool(ranges))


def safe_relative(path: str) -> bool:
    try:
        TypeAdapter(RepoPath).validate_python(path)
        protect_path(path)
        return not any(part.casefold() in _PROTECTED_DIRS for part in path.split("/"))
    except ValueError:
        return False


def folder_roots() -> tuple[Path, ...]:
    if os.environ.get("GRAPHSYNC_PUBLIC_ORIGIN"):
        return ()
    configured = os.environ.get("GRAPHSYNC_SKILL_ROOTS")
    if configured is None:
        return tuple(path for path in (Path.home() / ".agents/skills", Path.home() / ".codex/skills") if path.is_dir())
    return tuple(Path(value) for value in configured.split(os.pathsep) if value and Path(value).is_absolute())


def _reparse(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _folder(location: str) -> Path:
    root = Path(location)
    if root.is_absolute() and ".." not in root.parts and not root.drive.startswith("\\\\"):
        for allowed in folder_roots():
            if root.is_relative_to(allowed):
                rel = root.relative_to(allowed)
                if (not rel.parts or safe_relative(rel.as_posix())) and all(
                    not _reparse(part.lstat()) for part in (root, *root.parents)
                ) and root.is_dir():
                    return root
    raise ProjectError("skill_folder_denied", "Choose a folder within an operator-configured skill root.", status=403)


def _read_document(path: Path) -> bytes | None:
    previous = path.lstat()
    if _reparse(previous) or not stat.S_ISREG(previous.st_mode) or previous.st_nlink != 1:
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if opened.st_size > MAX_SKILL_BYTES or opened.st_nlink != 1 or not os.path.samestat(previous, opened):
            return None
        # Resolve the opened handle before reading. A concurrent rename or junction swap
        # between discovery and open must never turn an allowed file into a host-data read.
        if os.name == "nt":
            from ctypes import WinDLL, create_unicode_buffer
            from ctypes.wintypes import DWORD, HANDLE, LPWSTR
            from msvcrt import get_osfhandle

            get_path = WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
            get_path.argtypes = (HANDLE, LPWSTR, DWORD, DWORD)
            get_path.restype = DWORD
            buffer = create_unicode_buffer(32768)
            count = get_path(get_osfhandle(stream.fileno()), buffer, len(buffer), 0)
            if not 0 < count < len(buffer) or Path(buffer.value.removeprefix("\\\\?\\")) != path:
                return None
        elif Path("/proc/self/fd").is_dir():
            if Path(os.readlink(f"/proc/self/fd/{stream.fileno()}")) != path:
                return None
        else:
            # No handle path on this host: reopen relative to pinned, no-follow directory FDs.
            directory = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
            try:
                for part in path.parts[1:-1]:
                    child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                    os.close(directory)
                    directory = child
                if not os.path.samestat(opened, os.stat(path.name, dir_fd=directory, follow_symlinks=False)):
                    return None
            finally:
                os.close(directory)
        return stream.read(MAX_SKILL_BYTES + 1)


def read_folder(location: str) -> tuple[str, SourceManifest]:
    try:
        root = _folder(location)
        pending = [root]
        files: list[SourceFile] = []
        visited = 0
        truncated = False
        while pending and visited < _MAX_WALK_ENTRIES and len(files) < MAX_ENTRIES:
            parent = pending.pop()
            with os.scandir(parent) as entries:
                batch = sorted(islice(entries, _MAX_WALK_ENTRIES - visited + 1), key=lambda item: item.name)
            for entry in batch:
                visited += 1
                if visited > _MAX_WALK_ENTRIES or len(files) >= MAX_ENTRIES:
                    truncated = True
                    break
                path = Path(entry.path)
                relative = path.relative_to(root)
                if not safe_relative(relative.as_posix()) or _reparse(entry.stat(follow_symlinks=False)):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if len(relative.parts) < 5:
                        pending.append(path)
                    else:
                        truncated = True
                elif entry.name == "SKILL.md":
                    content = _read_document(path)
                    file = source_file(relative.as_posix(), content) if content is not None else None
                    if file:
                        files.append(file)
                    else:
                        truncated = True
        files.sort(key=lambda file: file.path)
        manifest = SourceManifest(files=tuple(files), truncated=truncated or bool(pending))
        revision = hashlib.sha256(manifest.model_dump_json().encode()).hexdigest()
        return revision, manifest
    except (OSError, UnicodeError):
        raise ProjectError("skill_folder_unavailable", "The selected skill folder could not be read.", status=409) from None


def read_github(location: str, branch: str, subfolder: str) -> tuple[str, str, str, SourceManifest]:
    if subfolder and not safe_relative(subfolder):
        raise ProjectError("skill_subfolder_invalid", "Use a relative repository folder.", status=422)
    try:
        owner, repo, url = _github_identity(location)
        ref = TypeAdapter(BranchRef).validate_python("refs/heads/" + branch.removeprefix("refs/heads/")) if branch else None
        with TemporaryDirectory(prefix="graphsync-skill-source-") as temp:
            home = Path(temp)
            checkout = home / "checkout"
            _clone(url, checkout, ref, home, 80)
            git = GitSource(checkout)
            # The default branch is chosen by Git at clone time.
            if ref is None:
                ref = TypeAdapter(BranchRef).validate_python(git._read(
                    ("symbolic-ref", "--quiet", "HEAD"), max_bytes=1024,
                ).decode().strip())
            sha = git.ref_head(ref)
            tree = git.tree(sha, (subfolder,) if subfolder else (), max_bytes=MAX_TREE_BYTES)
            selected = []
            truncated = False
            for item in tree:
                path = item.path.decode("utf-8", errors="replace")
                if path.rsplit("/", 1)[-1] != "SKILL.md" or not safe_relative(path):
                    continue
                if item.mode not in {b"100644", b"100755"} or item.size is None or item.size > MAX_SKILL_BYTES:
                    truncated = True
                elif len(selected) == MAX_ENTRIES:
                    truncated = True
                    break
                else:
                    selected.append(item)
            blobs = git.blobs(selected)
            files = []
            for item in selected:
                file = source_file(item.path.decode("utf-8"), blobs[item.oid])
                if file:
                    files.append(file)
                else:
                    truncated = True
            return f"https://github.com/{owner}/{repo}", ref, sha, SourceManifest(files=tuple(files), truncated=truncated)
    except CloneError as error:
        raise ProjectError(error.code, str(error), status=error.status) from None
    except (GitSourceError, OSError, ValueError):
        raise ProjectError("skill_github_unavailable", "Check the public repository, branch, and skill folder.", status=422) from None
