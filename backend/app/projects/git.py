"""Checkout observations and dedicated branch initialization for project registration and the board."""

import os
from pathlib import Path

from app.workspace.git import GitRepository

from .models import BranchHead


class ProjectRepository(GitRepository):
    def identity(self) -> str:
        raw = self._git(self.root, "rev-parse", "--path-format=absolute", "--git-common-dir")
        return os.path.normcase(str(Path(raw.decode("utf-8").rstrip("\r\n")).resolve(strict=True)))

    def local_branches(self) -> tuple[BranchHead, ...]:
        rows = self._git(
            self.root, "for-each-ref", "--format=%(objecttype)%00%(refname)%00%(objectname)", "refs/heads/",
        )
        branches = []
        for row in rows.splitlines():
            kind, ref, commit = row.decode("utf-8").split("\0")
            if kind == "commit":
                branches.append(BranchHead(ref=ref, commit_sha=commit))
        return tuple(branches)

    def create_integration(self, project_id, sha: str) -> str:
        ref = f"refs/heads/factory/integration/{project_id.hex[:12]}"
        self._git(self.root, "update-ref", "--no-deref", ref, sha, "0" * len(sha))
        return ref

    def dirty(self) -> bool:
        self._check_filters(self.root)
        return bool(self._git(
            self.root, "status", "--porcelain=v1", "-z", "--no-renames",
            "--untracked-files=normal", "--ignore-submodules=dirty",
        ))
