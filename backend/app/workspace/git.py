"""Read Git identity and create isolated worktrees through Git's own commands."""

from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import stat
from subprocess import CompletedProcess, DEVNULL, run, TimeoutExpired

from pydantic import TypeAdapter

from app.contracts.domain import BranchRef, CommitSha, RepoPath

_ref_type = TypeAdapter(BranchRef)
_sha_type = TypeAdapter(CommitSha)
_path_type = TypeAdapter(RepoPath)


class GitError(ValueError):
    pass


@dataclass(frozen=True)
class Checkout:
    path: Path
    head: str | None
    ref: str | None


@dataclass(frozen=True)
class Revision:
    head: str
    overlay_hash: str | None


class GitRepository:
    def __init__(self, root: Path, managed_root: Path) -> None:
        self.root = root.resolve(strict=True)
        self._disabled_hooks = managed_root / ".disabled-hooks"
        if self._disabled_hooks.exists() or self._disabled_hooks.is_symlink():
            raise GitError("The managed workspace has an unexpected hooks path")
        top = self._git(self.root, "rev-parse", "--show-toplevel").decode("utf-8").strip()
        if Path(top).resolve(strict=True) != self.root:
            raise GitError("The registered path must be the Git worktree root")

    def _git(self, root: Path, *args: str, allowed: tuple[int, ...] = (0,)) -> bytes:
        return self._git_result(root, *args, allowed=allowed).stdout

    def _git_result(self, root: Path, *args: str, allowed: tuple[int, ...] = (0,)) -> CompletedProcess[bytes]:
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        env["GIT_CONFIG_GLOBAL"] = os.devnull
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GIT_OPTIONAL_LOCKS"] = "0"
        env["GIT_NO_LAZY_FETCH"] = "1"
        try:
            result = run(
                ["git", "--no-replace-objects", "--literal-pathspecs", "-c", f"core.hooksPath={self._disabled_hooks}",
                 "-c", "core.fsmonitor=false", "-c", "submodule.recurse=false", "-C", str(root), *args],
                capture_output=True, stdin=DEVNULL, env=env, timeout=45,
            )
        except (OSError, TimeoutExpired) as error:
            raise GitError(f"Git {args[0]} could not complete") from error
        if result.returncode not in allowed:
            raise GitError(f"Git {args[0]} failed with exit code {result.returncode}")
        return result

    def head(self, root: Path | None = None) -> str:
        value = self._git(root or self.root, "rev-parse", "--verify", "HEAD^{commit}")
        return _sha_type.validate_python(value.decode("ascii").strip())

    def ref_head(self, ref: str) -> str:
        ref = _ref_type.validate_python(ref)
        value = self._git(self.root, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
        return _sha_type.validate_python(value.decode("ascii").strip())

    def worktrees(self) -> tuple[Checkout, ...]:
        output = self._git(self.root, "worktree", "list", "--porcelain", "-z")
        worktrees = []
        for record in output.split(b"\0\0"):
            fields = dict(line.decode("utf-8").partition(" ")[::2] for line in record.split(b"\0") if line)
            if "worktree" in fields and "bare" not in fields and "prunable" not in fields:
                worktrees.append(Checkout(Path(fields["worktree"]).resolve(), fields.get("HEAD"), fields.get("branch")))
        return tuple(worktrees)

    def create(self, path: Path, ref: str, base: str, *, adopt: bool) -> None:
        ref = _ref_type.validate_python(ref)
        base = _sha_type.validate_python(base)
        if path.exists() or path.is_symlink():
            raise GitError("The allocated worktree path already exists")
        self._check_filters(self.root)
        if any(checkout.ref == ref for checkout in self.worktrees()):
            raise GitError("The branch is checked out elsewhere")
        if adopt and self.ref_head(ref) != base:
            raise GitError("The existing branch moved after approval")
        branch = ref.removeprefix("refs/heads/")
        args = ("--", str(path), branch) if adopt else ("-b", branch, "--", str(path), base)
        self._git(self.root, "worktree", "add", *args)

    def revision(self, path: Path, ref: str) -> Revision:
        self._check_filters(path)
        if self._git(path, "symbolic-ref", "--quiet", "HEAD", allowed=(0, 1)).decode("utf-8").strip() != ref:
            raise GitError("The worktree branch changed before observation")
        head = self.head(path)
        args = ("status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all", "--ignore-submodules=dirty")
        state = self._git(path, *args)
        digest = sha256(state)
        for entry in state.split(b"\0"):
            if not entry:
                continue
            name = _path_type.validate_python(entry[3:].decode("utf-8"))
            digest.update(self._git(path, "ls-files", "--stage", "-z", "--", name))
            self._hash_entry(path, name, digest)
        if self.head(path) != head or self._git(path, *args) != state or (
            self._git(path, "symbolic-ref", "--quiet", "HEAD", allowed=(0, 1)).decode("utf-8").strip() != ref
        ):
            raise GitError("Git state changed while reading the worktree")
        return Revision(head, digest.hexdigest() if state else None)

    def _check_filters(self, root: Path) -> None:
        filters = self._git(root, "config", "--get-regexp", r"^filter\..*\.(clean|smudge|process)$", allowed=(0, 1))
        if filters:
            raise GitError("External Git content filters require a supported isolated host")

    @staticmethod
    def _hash_entry(root: Path, name: str, digest) -> None:
        path = root / name
        if not path.parent.resolve().is_relative_to(root):
            raise GitError("A changed file resolves outside the worktree")
        try:
            before = path.lstat()
        except FileNotFoundError:
            digest.update(b"deleted\0")
            return
        if path.is_symlink():
            data = os.fsencode(os.readlink(path))
        elif stat.S_ISREG(before.st_mode):
            with path.open("rb") as stream:
                opened = os.fstat(stream.fileno())
                if (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
                    raise GitError("A changed file moved while opening the worktree entry")
                data = sha256()
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    data.update(chunk)
                data = data.digest()
        else:
            raise GitError("A changed path is not a supported worktree entry")
        after = path.lstat()
        if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
            raise GitError("A changed file moved while reading the worktree")
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
