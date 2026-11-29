"""Construct immutable merge objects and conditionally publish a managed ref."""

from dataclasses import dataclass

from pydantic import TypeAdapter

from app.contracts.domain import CommitSha

from .git import GitError, GitRepository

_sha_type = TypeAdapter(CommitSha)


@dataclass(frozen=True)
class MergeObjects:
    commit: str | None
    conflicts: bool


class MergeGit(GitRepository):
    def prepare(self, target: str, source: str) -> MergeObjects:
        target = _sha_type.validate_python(target)
        source = _sha_type.validate_python(source)
        self._check_filters(self.root)
        drivers = self._git(self.root, "config", "--get-regexp", r"^merge\..*\.driver$", allowed=(0, 1))
        if drivers:
            raise GitError("External Git merge drivers require a supported isolated host")
        result = self._git_result(self.root, "merge-tree", "--write-tree", "--no-messages", target, source,
                                  allowed=(0, 1))
        if result.returncode == 1:
            return MergeObjects(None, True)
        tree = _sha_type.validate_python(result.stdout.decode("ascii").splitlines()[0])
        output = self._git(self.root, "-c", "user.name=GraphSync Factory", "-c",
                           "user.email=graphsync@users.noreply.github.com", "commit-tree", "--no-gpg-sign",
                           tree, "-p", target, "-p", source, "-m", "GraphSync merge candidate")
        commit = _sha_type.validate_python(output.decode("ascii").strip())
        return MergeObjects(commit, False)

    def publish(self, ref: str, candidate: str, expected: str) -> None:
        self.require_publishable(ref)
        self._git(self.root, "update-ref", "--no-deref", ref, _sha_type.validate_python(candidate),
                  _sha_type.validate_python(expected))

    def remember_candidate(self, ref: str, candidate: str) -> None:
        candidate = _sha_type.validate_python(candidate)
        self._git(self.root, "update-ref", "--no-deref", ref, candidate, "0" * len(candidate))

    def require_publishable(self, ref: str) -> None:
        if not ref.startswith("refs/heads/factory/integration/"):
            raise GitError("Only factory-owned integration branches can be updated by the service")
        self.ref_head(ref)
        symbolic = self._git(self.root, "symbolic-ref", "--quiet", ref, allowed=(0, 1))
        if symbolic or any(checkout.ref == ref for checkout in self.worktrees()):
            raise GitError("The integration ref is symbolic or checked out")
