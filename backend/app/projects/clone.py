"""Prepare public GitHub sources without changing a human checkout."""

from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import signal
from subprocess import DEVNULL, Popen, TimeoutExpired, run
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic

from pydantic import TypeAdapter

from app.contracts.domain import BranchRef

from .git import ProjectRepository

_GITHUB_REPO = re.compile(
    r"https://github\.com/([A-Z0-9](?:[A-Z0-9-]{0,37}[A-Z0-9])?)/([A-Z0-9_.-]{1,104})/?",
    re.ASCII | re.IGNORECASE,
)
_REF = TypeAdapter(BranchRef)
_MARKER = "graphsync-managed-clone.json"
_CLONE_BUDGET = 90.0
_TRANSPORT_BUDGET = 80.0
_LOCKS = tuple(Lock() for _ in range(32))


class CloneError(ValueError):
    def __init__(self, code: str, message: str, *, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def _github_identity(value: str) -> tuple[str, str, str]:
    match = _GITHUB_REPO.fullmatch(value)
    if match is None:
        raise CloneError("invalid_github_url", "Enter a public HTTPS GitHub repository URL.", status=422)
    owner, repo = map(str.lower, match.groups())
    repo = repo.removesuffix(".git")
    if len(repo) > 100 or not repo.strip(".") or repo.endswith(".git"):
        raise CloneError("invalid_github_url", "Enter a public HTTPS GitHub repository URL.", status=422)
    return owner, repo, f"https://github.com/{owner}/{repo}.git"


def _git_env(home: Path) -> dict[str, str]:
    keep = {"PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "PATHEXT", "TEMP", "TMP", "LANG", "LC_ALL"}
    env = {key: value for key, value in os.environ.items() if key.upper() in keep}
    env.update(
        HOME=str(home), USERPROFILE=str(home), CURL_HOME=str(home),
        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
        GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1",
    )
    return env


def _command(url: str, destination: Path, branch: str | None, home: Path) -> list[str]:
    command = [
        "git", "--no-replace-objects", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
        "-c", "credential.helper=", "-c", "credential.interactive=false", "-c", "core.askPass=",
        "-c", "http.extraHeader=", "-c", "http.followRedirects=false", "-c", "http.sslVerify=true",
        "-c", f"core.hooksPath={home / 'disabled-hooks'}", "-c", "core.fsmonitor=false",
        "-c", "core.protectNTFS=true", "-c", "core.protectHFS=true", "-c", "submodule.recurse=false",
        "clone", "--quiet", "--no-local", "--no-recurse-submodules", "--template=", "--config", "core.symlinks=false",
    ]
    if branch is not None:
        command.append(f"--branch={branch.removeprefix('refs/heads/')}")
    return [*command, "--", url, str(destination)]


def _stop_clone(process: Popen) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        try:
            taskkill = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32" / "taskkill.exe"
            run([str(taskkill), "/F", "/T", "/PID", str(process.pid)],
                stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL, timeout=5, check=False)
        except (OSError, TimeoutExpired):
            pass
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if process.poll() is None:
        process.kill()
    process.wait()


def _clone(url: str, destination: Path, branch: str | None, home: Path, timeout: float) -> None:
    if timeout <= 0:
        raise CloneError("github_clone_timeout", "The GitHub clone did not finish in time.", status=504)
    try:
        with Popen(
            _command(url, destination, branch, home), cwd=home,
            stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL, env=_git_env(home),
            start_new_session=os.name != "nt",
        ) as process:
            try:
                exit_code = process.wait(timeout=timeout)
            except TimeoutExpired:
                _stop_clone(process)
                raise CloneError("github_clone_timeout", "The GitHub clone did not finish in time.", status=504) from None
    except OSError:
        raise CloneError("github_clone_unavailable", "Git could not start the GitHub clone.", status=503) from None
    if exit_code != 0:
        raise CloneError(
            "github_clone_failed", "GitHub could not provide that public repository or branch.", status=502,
        )


def _safe_directory(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink() and not path.is_junction() and path.resolve(strict=True) == path


class GitHubCloner:
    def __init__(self, storage_root: Path, workspace_root: Path) -> None:
        self._root = storage_root
        self._workspace_root = workspace_root

    def _validate(self, path: Path, url: str, branch: str | None) -> str:
        if not _safe_directory(path) or not _safe_directory(path / ".git"):
            raise CloneError("clone_conflict", "The managed clone path is unavailable.")
        repository = ProjectRepository(path, self._workspace_root)
        origin = repository._git(path, "config", "--local", "--get", "remote.origin.url").decode("ascii").strip()
        if origin != url:
            raise CloneError("clone_conflict", "The managed checkout has a different origin.")
        if branch is None:
            branch = repository._git(path, "symbolic-ref", "--quiet", "HEAD").decode("utf-8").strip()
        ref = _REF.validate_python(branch)
        repository.ref_head(ref)
        return ref

    def _existing(self, path: Path, url: str, branch: str | None) -> str:
        if not _safe_directory(path) or not _safe_directory(path / ".git"):
            raise CloneError("clone_conflict", "The existing clone path is unavailable.")
        marker = path / ".git" / _MARKER
        if marker.is_symlink() or not marker.is_file() or marker.stat().st_size > 1024:
            raise CloneError("clone_conflict", "The existing path is outside GraphSync's managed clones.")
        identity = json.loads(marker.read_text(encoding="utf-8"))
        if not isinstance(identity, dict) or identity.get("url") != url or not isinstance(identity.get("ref"), str):
            raise CloneError("clone_conflict", "The existing path has different checkout ownership.")
        return self._validate(path, url, branch or identity["ref"])

    @contextmanager
    def checkout(self, github_url: str, branch: str | None) -> Iterator[tuple[Path, str]]:
        owner, repo, url = _github_identity(github_url)
        digest = sha256(url.encode("ascii")).hexdigest()
        deadline = monotonic() + _CLONE_BUDGET
        slot = _LOCKS[int(digest[:8], 16) % len(_LOCKS)]
        if not slot.acquire(timeout=_CLONE_BUDGET):
            raise CloneError("github_clone_busy", "A clone is still being prepared. Try again.")
        try:
            try:
                parent = self._root.parent.resolve(strict=True)
                root = parent / self._root.name
                root.mkdir(exist_ok=True)
                if not _safe_directory(root):
                    raise CloneError("clone_conflict", "The managed clone directory is unavailable.")
                destination = root / f"{owner}--{repo[:55]}--{digest[:20]}"
                if destination.exists() or destination.is_symlink() or destination.is_junction():
                    ref = self._existing(destination, url, branch)
                else:
                    ref = self._prepare(root, destination, url, branch, deadline)
            except CloneError:
                raise
            except (OSError, ValueError):
                raise CloneError("clone_unavailable", "GraphSync could not verify or prepare the managed clone.") from None
            yield destination, ref
        finally:
            slot.release()

    def _prepare(self, root: Path, destination: Path, url: str, branch: str | None, deadline: float) -> str:
        with TemporaryDirectory(prefix=".staging-", dir=root) as directory:
            home = Path(directory).resolve(strict=True)
            if home.parent != root:
                raise CloneError("clone_conflict", "The managed staging directory is unavailable.")
            staged = home / "checkout"
            _clone(url, staged, branch, home, min(_TRANSPORT_BUDGET, deadline - monotonic()))
            ref = self._validate(staged, url, branch)
            (staged / ".git" / _MARKER).write_text(json.dumps({"url": url, "ref": ref}) + "\n", encoding="utf-8")
            if destination.exists() or destination.is_symlink() or destination.is_junction():
                return self._existing(destination, url, branch)
            try:
                staged.rename(destination)
            except OSError:
                if destination.exists():
                    return self._existing(destination, url, branch)
                raise
            return ref
