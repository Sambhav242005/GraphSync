"""Publish a reviewed source edit as a new local branch without checkout."""

from collections.abc import Callable
from dataclasses import dataclass
import os
from pathlib import Path
from subprocess import DEVNULL, TimeoutExpired, run
from tempfile import TemporaryDirectory
from typing import Annotated
from uuid import UUID, uuid5

from pydantic import Field, TypeAdapter

from app.contracts.domain import BranchRef, CommitSha, ContentHash, Contract, Snapshot
from app.db import Database
from app.projects.service import ProjectError

from .graph import GraphService
from .source_edit import GraphEditPreviewRequest, GraphSourceService

_SHA = TypeAdapter(CommitSha)
_EDIT_REF_PREFIX = "refs/heads/factory/edits/"


class GraphEditCommitRequest(GraphEditPreviewRequest):
    expected_preview_hash: ContentHash
    approve: Annotated[bool, Field(strict=True)]


class GraphEditCommitResult(Contract):
    scope: Snapshot
    proposal_id: UUID
    branch_ref: BranchRef
    commit_sha: CommitSha
    preview_hash: ContentHash
    created: bool


class _GitUnavailable(ValueError):
    pass


@dataclass(frozen=True)
class _Tip:
    sha: str
    created: bool


class _EditGit:
    def __init__(self, repo_root: Path, temporary: Path) -> None:
        self._repo = repo_root
        self._temporary = temporary

    def _git(self, *args: str, payload: bytes | None = None, scratch_index: bool = False,
             allowed: tuple[int, ...] = (0,)) -> bytes:
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        env.update(
            GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS="0",
            GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0",
        )
        if scratch_index:
            env["GIT_INDEX_FILE"] = str(self._temporary / "index")
        try:
            result = run(
                ["git", "--no-replace-objects", "--literal-pathspecs", "-c", "protocol.allow=never",
                 "-c", f"core.hooksPath={self._temporary / 'disabled-hooks'}", "-c", "core.fsmonitor=false",
                 "-c", "submodule.recurse=false", "-c", "user.name=GraphSync Factory",
                 "-c", "user.email=graphsync@users.noreply.github.com", "-C", str(self._repo), *args],
                input=payload, stdin=DEVNULL if payload is None else None, capture_output=True,
                timeout=10, env=env, check=False,
            )
        except (OSError, TimeoutExpired) as error:
            raise _GitUnavailable from error
        if result.returncode not in allowed:
            raise _GitUnavailable
        return result.stdout

    def _mode(self, scope: Snapshot, path: str, original: bytes) -> str:
        data = self._git("ls-tree", "-z", "--full-tree", scope.commit_sha, "--", path)
        header, separator, selected = data.partition(b"\t")
        if not separator or selected != path.encode("utf-8") + b"\0":
            raise ProjectError("source_hash_changed", "The reviewed file is unavailable at the base commit.")
        try:
            mode, kind, oid = header.decode("ascii").split(" ")
        except ValueError:
            raise ProjectError("source_hash_changed", "The reviewed file is unavailable at the base commit.") from None
        if mode not in {"100644", "100755"} or kind != "blob":
            raise ProjectError("source_edit_denied", "Only an existing regular source file can be edited.", status=403)
        original_oid = self._git("hash-object", "--no-filters", "-t", "blob", "--stdin", payload=original)
        if original_oid.decode("ascii").strip() != oid:
            raise ProjectError("source_hash_changed", "The reviewed source blob changed.")
        return mode

    def _tree(self, scope: Snapshot, changes: dict[str, tuple[bytes | None, bytes]]) -> str:
        self._git("read-tree", scope.commit_sha, scratch_index=True)
        entries = bytearray()
        for path, (original, updated) in sorted(changes.items()):
            if original is None:
                if self._git("ls-tree", "-z", "--full-tree", scope.commit_sha, "--", path):
                    raise ProjectError("edit_branch_conflict", "The proposed new path already exists.")
                mode = "100644"
            else:
                mode = self._mode(scope, path, original)
            blob = _SHA.validate_python(
                self._git("hash-object", "-w", "--no-filters", "-t", "blob", "--stdin", payload=updated)
                .decode("ascii").strip()
            )
            entries.extend(f"{mode} {blob}\t".encode("ascii") + path.encode("utf-8") + b"\0")
        self._git("update-index", "-z", "--index-info", payload=bytes(entries), scratch_index=True)
        return _SHA.validate_python(self._git("write-tree", scratch_index=True).decode("ascii").strip())

    def _previous(self, ref: str, tree: str, base: str, message: str) -> str | None:
        symref = self._git("symbolic-ref", "--quiet", ref, allowed=(0, 1))
        if symref:
            raise ProjectError("edit_branch_conflict", "The reserved edit branch is a symbolic ref.")
        value = self._git("show-ref", "--verify", "--hash", ref, allowed=(0, 1, 128)).decode("ascii").strip()
        if not value:
            return None
        sha = _SHA.validate_python(value)
        description = self._git(
            "show", "--no-notes", "--no-show-signature", "--format=%T%x00%P%x00%s", "-s", sha,
        )
        if description != f"{tree}\0{base}\0{message}\n".encode("ascii"):
            raise ProjectError("edit_branch_conflict", "The reserved edit branch already points to another commit.")
        return sha

    def publish(self, scope: Snapshot, path: str, original: bytes, updated: bytes, proposal: UUID,
                preview_hash: str, recheck: Callable[[], None]) -> _Tip:
        return self.publish_files(scope, {path: (original, updated)}, proposal, preview_hash, recheck)

    def publish_files(self, scope: Snapshot, changes: dict[str, tuple[bytes | None, bytes]], proposal: UUID,
                      preview_hash: str, recheck: Callable[[], None]) -> _Tip:
        branch = f"{_EDIT_REF_PREFIX}{proposal}"
        message = f"GraphSync approved edit {preview_hash}"
        tree = self._tree(scope, changes)
        previous = self._previous(branch, tree, scope.commit_sha, message)
        recheck()
        if previous is not None:
            return _Tip(previous, False)
        commit = _SHA.validate_python(self._git(
            "commit-tree", "--no-gpg-sign", tree, "-p", scope.commit_sha, "-m", message,
        ).decode("ascii").strip())
        commands = (
            f"start\nverify {scope.ref} {scope.commit_sha}\ncreate {branch} {commit}\nprepare\ncommit\n"
        ).encode("utf-8")
        try:
            self._git("update-ref", "--no-deref", "--stdin", payload=commands)
        except _GitUnavailable:
            recheck()
            previous = self._previous(branch, tree, scope.commit_sha, message)
            if previous is not None:
                return _Tip(previous, False)
            raise ProjectError("edit_branch_conflict", "Git could not safely create the reserved edit branch.") from None
        return _Tip(commit, True)


class GraphEditBranchService:
    def __init__(self, database: Database, graph: GraphService) -> None:
        self._database = database
        self._graph = graph
        self._sources = GraphSourceService(database, graph)

    def commit(self, project_id: UUID, request: GraphEditCommitRequest) -> GraphEditCommitResult:
        if not request.approve:
            raise ProjectError("edit_approval_required", "Explicit approval is required to create an edit branch.", status=403)
        prepared = self._sources.prepare_edit(project_id, request)
        preview = prepared.preview
        if preview.preview_hash != request.expected_preview_hash:
            raise ProjectError("edit_preview_changed", "Review the current edit preview before approving it.")
        if not preview.syntax.valid:
            raise ProjectError("edit_syntax_invalid", "The reviewed change failed the syntax check.", status=422)
        if prepared.original == prepared.updated:
            raise ProjectError("edit_no_changes", "The approved replacement makes no changes.", status=422)
        with self._database.read(project_id) as repos:
            project, current = self._graph._scope(repos, request)
            if current != preview.scope:
                raise ProjectError("edit_preview_changed", "The graph changed. Review a new preview first.")
        proposal = uuid5(project_id, f"approved-edit:{preview.preview_hash}")

        def recheck() -> None:
            with self._database.read(project_id) as repos:
                selected, scope = self._graph._scope(repos, request)
                if selected != project or scope != preview.scope:
                    raise ProjectError("edit_preview_changed", "The graph changed. Review a new preview first.")

        try:
            with TemporaryDirectory(prefix="graphsync-edit-") as temporary:
                git = _EditGit(Path(project.repo_root), Path(temporary))
                tip = git.publish(
                    preview.scope, preview.path, prepared.original, prepared.updated,
                    proposal, preview.preview_hash, recheck,
                )
        except (OSError, _GitUnavailable):
            raise ProjectError("edit_git_unavailable", "The reviewed edit could not be prepared safely.") from None
        return GraphEditCommitResult(
            scope=preview.scope, proposal_id=proposal, branch_ref=f"{_EDIT_REF_PREFIX}{proposal}",
            commit_sha=tip.sha, preview_hash=preview.preview_hash, created=tip.created,
        )
