"""Exercise the just-built Windows ZIP without using the development servers or database."""

import contextlib
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from zipfile import ZipFile

from package_windows import ROOT, OUTPUT, clean_env, git


def fetch(port, path, expected=200):
    with contextlib.closing(HTTPConnection("127.0.0.1", port, timeout=5)) as client:
        client.request("GET", path)
        response = client.getresponse()
        if response.status != expected:
            raise AssertionError((path, response.status))
        return json.loads(response.read())


@contextlib.contextmanager
def running(app, env):
    with socket.socket() as one, socket.socket() as two:
        one.bind(("127.0.0.1", 0))
        two.bind(("127.0.0.1", 0))
        web, api = one.getsockname()[1], two.getsockname()[1]
    command = [app / "runtime/python/python.exe", "-I", "-B", app / "scripts/desktop.py", "--no-browser",
               "--web-port", str(web), "--api-port", str(api)]
    options = dict(cwd=app, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    with subprocess.Popen(command, **options) as proc:
        try:
            deadline = monotonic() + 65
            while proc.poll() is None and monotonic() < deadline:
                try:
                    if fetch(web, "/api/health").get("api_version") == "v1":
                        break
                except (OSError, HTTPException):
                    sleep(0.25)
            else:
                raise RuntimeError(f"Portable server failed to start (exit {proc.poll()})")
            fetch(api, "/api/v1/projects", 401)
            yield web
        finally:
            if proc.poll() is None:
                subprocess.run([*command, "--stop"], check=True, timeout=12, **options)
                if proc.wait(timeout=60):
                    raise RuntimeError("Launch process failed during shutdown")


def smoke(archive):
    expected = archive.with_suffix(".zip.sha256").read_text().split()[0]
    if sha256(archive.read_bytes()).hexdigest() != expected:
        raise ValueError("Release archive checksum mismatch")
    with TemporaryDirectory(prefix="gs extracted ") as folder:
        base = Path(folder)
        with ZipFile(archive) as z:
            if any(not name.startswith("GraphSync/") or ".." in Path(name).parts for name in z.namelist()):
                raise ValueError("Unexpected ZIP entry")
            z.extractall(base)
        app = base / "GraphSync"
        info = json.loads((app / "release.json").read_bytes())
        print("Release", info, flush=True)
        profile = base / "profile"
        profile.mkdir()
        env = clean_env()
        env.update(USERPROFILE=str(profile), HOME=str(profile), APPDATA=str(profile), LOCALAPPDATA=str(profile),
                   TEMP=str(profile), TMP=str(profile), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        env["PATH"] = os.pathsep.join([str(Path(os.environ["SYSTEMROOT"]) / "System32"),
                                       str(Path(shutil.which("git")).parent)])
        for name in ("python.exe", "node.exe", "npm.cmd"):
            if shutil.which(name, path=env["PATH"]):
                raise RuntimeError(f"Smoke environment still contains {name}")
        repo = base / "sample repository"
        repo.mkdir()
        (repo / "result.py").write_text("def total(a, b):\n    return a + b\n")
        for args in (["init", "-q", "-b", "main"], ["add", "result.py"], ["commit", "-qm", "Initial"]):
            subprocess.run(["git", "-c", "user.email=test@example.invalid", "-c", "user.name=Test", *args],
                           cwd=repo, env=env, check=True, timeout=10)
        with running(app, env) as port:
            if fetch(port, "/api/workspace/projects") != []:
                raise AssertionError("Packaged data was not empty")
            subprocess.run(["node", ROOT / "scripts/portable_board.cjs", str(port), repo],
                           cwd=ROOT / "frontend", timeout=60, check=True)
            project, = fetch(port, "/api/workspace/projects")
            print("Registered project in clean browser and stopped the packaged services", flush=True)
        with running(app, env) as port:
            restored, = fetch(port, "/api/workspace/projects")
            assert project["id"] == restored["id"]
        with contextlib.closing(sqlite3.connect(app / ".graphsync/factory.sqlite3")) as connection:
            assert connection.execute("pragma quick_check").fetchone() == ("ok",)
            assert not connection.execute("pragma foreign_key_check").fetchall()
        print("Restart persisted the same project. Private API denied anonymous access. Database checks passed.")


if __name__ == "__main__":
    smoke(OUTPUT / f"GraphSync-Windows-x64-{git('rev-parse', 'HEAD')[:8]}.zip")
