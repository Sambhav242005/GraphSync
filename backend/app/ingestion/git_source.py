"""Read-only Git object access for an immutable snapshot."""

from collections.abc import Iterable
from dataclasses import dataclass
import os
from pathlib import Path
from subprocess import DEVNULL, PIPE, Popen
from tempfile import TemporaryFile
from threading import Timer


class GitSourceError(ValueError):
    pass


@dataclass(frozen=True)
class TreeEntry:
    path: bytes
    mode: bytes
    oid: str
    size: int | None


@dataclass(frozen=True)
class TreeChange:
    status: str
    path: bytes
    former_path: bytes | None = None


class GitSource:
    def __init__(self, root: Path) -> None:
        self._root = root.resolve(strict=True)
        self._verified: set[str] = set()
        top = self._read(("rev-parse", "--show-toplevel"), max_bytes=32_768).decode("utf-8").rstrip("\r\n")
        if Path(top).resolve(strict=True) != self._root:
            raise GitSourceError("The registered path must be the Git worktree root")

    def tree(self, commit: str, paths: Iterable[str], *, max_bytes: int) -> tuple[TreeEntry, ...]:
        self._verify_commit(commit)
        entries = self._read(("ls-tree", "--full-tree", "-rlz", commit, "--", *paths), max_bytes=max_bytes)
        result = []
        for entry in entries.split(b"\0"):
            if not entry:
                continue
            header, path = entry.split(b"\t", 1)
            mode, _, oid, size = header.split()
            result.append(TreeEntry(path, mode, oid.decode("ascii"), int(size) if size.isdigit() else None))
        return tuple(result)

    def _verify_commit(self, commit: str) -> None:
        if commit in self._verified:
            return
        actual = self._read(
            ("rev-parse", "--verify", "--end-of-options", f"{commit}^{{commit}}"), max_bytes=256,
        ).decode("ascii").strip()
        if actual != commit:
            raise GitSourceError("The snapshot identity must be an exact Git commit")
        self._verified.add(commit)

    def ref_head(self, ref: str) -> str:
        return self._read(
            ("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"), max_bytes=256,
        ).decode("ascii").strip()

    def changes(self, before: str, after: str, *, max_bytes: int) -> tuple[TreeChange, ...]:
        self._verify_commit(before)
        self._verify_commit(after)
        output = self._read(
            ("diff-tree", "--no-commit-id", "-r", "--name-status", "-z", "--no-ext-diff", "--no-textconv",
             "--find-renames=100%", "--ignore-submodules=none", "-l512", before, after, "--"),
            max_bytes=max_bytes,
        )
        if not output:
            return ()
        if not output.endswith(b"\0"):
            raise GitSourceError("Git returned an incomplete change list")
        fields = iter(output[:-1].split(b"\0"))
        result = []
        for status in fields:
            path = next(fields, None)
            if path is None:
                raise GitSourceError("Git returned a change without a path")
            if status == b"R100":
                destination = next(fields, None)
                if destination is None:
                    raise GitSourceError("Git returned a rename without a destination")
                result.append(TreeChange("R", destination, former_path=path))
            elif status in {b"A", b"D", b"M", b"T"}:
                result.append(TreeChange(status.decode("ascii"), path))
            else:
                raise GitSourceError("Git returned an unexpected tracked change")
        return tuple(result)

    def divergence(self, target: str, heads: Iterable[str]) -> dict[str, tuple[int, int]]:
        self._verify_commit(target)
        result = {target: (0, 0)}
        try:
            raw = self._read(("for-each-ref", f"--format=%(objectname) %(ahead-behind:{target})", "refs/heads/"),
                             max_bytes=2_000_000)
        except GitSourceError:
            # Older Git versions lack the bulk format. Bound the subprocess fallback.
            for head in list(dict.fromkeys(heads))[:24]:
                if head != target:
                    result[head] = self.distance(head, target)
        else:
            for line in raw.decode("ascii").splitlines():
                commit, ahead, behind = line.split()
                result[commit] = int(ahead), int(behind)
        return result

    def distance(self, head: str, target: str) -> tuple[int, int]:
        self._verify_commit(head)
        self._verify_commit(target)
        counts = self._read(("rev-list", "--left-right", "--count", head + "..." + target, "--"), max_bytes=256)
        ahead, behind = counts.split()
        return int(ahead), int(behind)

    def common_base(self, head: str, target: str) -> str | None:
        self._verify_commit(head)
        self._verify_commit(target)
        try:
            bases = self._read(("merge-base", "--all", head, target), max_bytes=4096).decode("ascii").splitlines()
        except GitSourceError:
            return None
        return bases[0] if len(bases) == 1 else None

    def outgoing(self, head: str, target: str) -> tuple[tuple[str, int], ...]:
        self._verify_commit(head)
        self._verify_commit(target)
        output = self._read(("log", "--max-count=12", "--no-show-signature", "--no-notes",
                             "--format=%H %ct", target + ".." + head, "--"), max_bytes=4096)
        return tuple((sha, int(stamp)) for sha, stamp in (line.split() for line in output.decode("ascii").splitlines()))

    def patch(self, before: str, after: str, path: str) -> str:
        self._verify_commit(before)
        self._verify_commit(after)
        return self._read(("diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames",
                           "--ignore-submodules=all", "--no-relative", before, after, "--", path),
                          max_bytes=32_768).decode("utf-8")

    def history(self, commit: str, path: str, *, limit: int) -> tuple[tuple[str, ...], bool]:
        self._verify_commit(commit)
        output = self._read(
            ("log", f"--max-count={limit}", "--format=%H", "--no-show-signature", "--no-notes", "--no-renames",
             commit, "--", path),
            max_bytes=limit * 128,
        )
        shallow = self._read(("rev-parse", "--is-shallow-repository"), max_bytes=32).strip() == b"true"
        return tuple(output.decode("ascii").splitlines()), shallow

    def blobs(self, entries: Iterable[TreeEntry]) -> dict[str, bytes]:
        sizes = {entry.oid: entry.size for entry in entries if entry.size is not None}
        if not sizes:
            return {}
        # An immutable tree already records each blob's exact size. Hashes select the same objects in the batch.
        output = self._read(
            ("cat-file", "--batch"),
            max_bytes=sum(size + len(oid) + 64 for oid, size in sizes.items()),
            input_bytes="".join(f"{oid}\n" for oid in sizes).encode("ascii"),
        )
        offset = 0
        blobs = {}
        for oid, size in sizes.items():
            expected = f"{oid} blob {size}\n".encode("ascii")
            if not output.startswith(expected, offset):
                raise GitSourceError("The Git batch disagreed with the snapshot tree")
            offset += len(expected)
            end = offset + size
            if output[end:end + 1] != b"\n":
                raise GitSourceError("The Git object has incomplete data")
            blobs[oid] = output[offset:end]
            offset = end + 1
        if offset != len(output):
            raise GitSourceError("The Git batch returned unexpected data")
        return blobs

    def _read(self, args: tuple[str, ...], *, max_bytes: int, input_bytes: bytes = b"") -> bytes:
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        env.update(
            GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS="0",
            GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0",
        )
        cmd = ["git", "--no-replace-objects", "--literal-pathspecs", "-C", str(self._root), *args]
        try:
            with TemporaryFile() as source:
                source.write(input_bytes)
                source.seek(0)
                with Popen(cmd, stdin=source, stdout=PIPE, stderr=DEVNULL, env=env) as process:
                    timer = Timer(20, process.kill)
                    timer.daemon = True
                    timer.start()
                    try:
                        output = process.stdout.read(max_bytes + 1)
                        if len(output) > max_bytes:
                            process.kill()
                            raise GitSourceError("Git output exceeded the index limit")
                        if process.wait():
                            raise GitSourceError(f"Git {args[0]} could not read the immutable snapshot")
                        return output
                    finally:
                        timer.cancel()
        except OSError as error:
            raise GitSourceError(f"Git {args[0]} could not complete") from error
