"""Windows launcher for an installed local GraphSync workspace."""

import argparse
import contextlib
import ctypes
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
BACKEND = ROOT / "backend"
DATA = ROOT / ".graphsync"
STOP = DATA / "desktop.stop"
HOST = "127.0.0.1"
WEB, API = 3052, 8052
PORTABLE = (ROOT / "release.json").is_file()


class LaunchError(Exception):
    pass


def ready():
    for port, path in ((API, "/api/v1/health"), (WEB, "/api/health"), (WEB, "/api/workspace/projects")):
        try:
            with contextlib.closing(HTTPConnection(HOST, port, timeout=2)) as conn:
                conn.request("GET", path)
                response = conn.getresponse()
                if response.status != 200:
                    return False
                if path.endswith("health") and json.load(response).get("api_version") != "v1":
                    return False
        except (OSError, HTTPException, ValueError, AttributeError):
            return False
    return True


def discover_codex():
    # Explorer may not inherit the native client path supplied inside Codex Desktop.
    if shutil.which("codex.exe"):
        return
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        probe = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command",
                                "(Get-AppxPackage -Name OpenAI.Codex).InstallLocation"],
                               creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True, timeout=12)
        if probe.returncode or not probe.stdout.strip():
            return
        directory = Path(probe.stdout.decode().strip()) / "app/resources"
        if directory.is_absolute() and (directory / "codex.exe").is_file():
            os.environ["PATH"] = str(directory) + os.pathsep + os.environ["PATH"]
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        pass  # The board can still open without Codex.


def show_board():
    # Open the user's browser from a process without the workspace API token.
    clean = {k: v for k, v in os.environ.items() if not k.upper().startswith("GRAPHSYNC_")}
    url = f"http://{HOST}:{WEB}/projects"
    subprocess.run([sys.executable, "-I", "-c", "import os,sys; os.startfile(sys.argv[1])", url],
                   env=clean, creationflags=subprocess.CREATE_NO_WINDOW, check=True, timeout=15)


def launch(open_browser):
    import uvicorn

    if PORTABLE:
        node = ROOT / "runtime/node.exe"
        cli = FRONTEND / "server.js"
        if not node.is_file() or not cli.is_file():
            raise LaunchError("GraphSync is incomplete. Extract the entire ZIP to a writable folder.")
        os.environ["GRAPHSYNC_DB_PATH"] = str(DATA / "factory.sqlite3")
    else:
        node = shutil.which("node.exe")
        cli = FRONTEND / "node_modules/next/dist/bin/next"
        if not node or not cli.is_file():
            raise LaunchError("GraphSync needs Node.js and the installed frontend dependencies. See README.md.")
    if os.getenv("GRAPHSYNC_PUBLIC_ORIGIN") or os.getenv("GRAPHSYNC_HOSTED") == "1":
        raise LaunchError("This launcher is for local workspaces only.")
    for port in (WEB, API):
        with socket.socket() as probe:
            try:
                probe.bind((HOST, port))
            except OSError:
                raise LaunchError(f"Local port {port} is already in use. Close the other server first.") from None

    STOP.unlink(missing_ok=True)
    allowed = {"SYSTEMROOT", "WINDIR", "USERPROFILE", "TEMP", "TMP", "PATH", "APPDATA", "LOCALAPPDATA",
               "PROGRAMFILES", "PATHEXT", "COMSPEC", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    env.update(NEXT_TELEMETRY_DISABLED="1", GRAPHSYNC_FIXTURES="0", NODE_ENV="production",
               GRAPHSYNC_API_PORT=str(API), PORT=str(WEB), HOSTNAME=HOST)
    options = dict(cwd=FRONTEND, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    if not PORTABLE and subprocess.run([node, cli, "build"], timeout=300, **options).returncode:
        raise LaunchError("The production build failed. Check the frontend installation and available memory.")
    if STOP.exists():
        return
    discover_codex()
    os.environ.setdefault("GRAPHSYNC_SYSTEM1", "ollama")
    os.environ.setdefault("GRAPHSYNC_OLLAMA_DECISION_MODEL", "d1:latest")
    os.environ["GRAPHSYNC_API_TOKEN"] = env["GRAPHSYNC_API_TOKEN"] = secrets.token_hex(32)
    os.chdir(BACKEND)
    sys.path.insert(0, str(BACKEND))
    server = uvicorn.Server(uvicorn.Config("app.main:app", host=HOST, port=API, proxy_headers=False,
                                          log_config=None, access_log=False))
    api = threading.Thread(target=server.run)
    api.start()
    web = None
    try:
        deadline = time.monotonic() + 60
        while api.is_alive() and not server.started and time.monotonic() < deadline:
            time.sleep(0.2)
        if not server.started:
            raise LaunchError("The GraphSync API could not start. Check the local workspace database.")
        command = [node, cli] if PORTABLE else [node, cli, "start", "--hostname", HOST, "--port", str(WEB)]
        web = subprocess.Popen(command, **options)
        deadline = time.monotonic() + 45
        while web.poll() is None and api.is_alive() and time.monotonic() < deadline:
            if ready():
                break
            time.sleep(0.3)
        else:
            raise LaunchError("GraphSync could not connect the board to the local API.")
        if open_browser:
            show_board()
        while not STOP.exists():
            if web.poll() is not None or not api.is_alive():
                raise LaunchError("A GraphSync service exited. Start GraphSync again to recover.")
            time.sleep(0.5)
    finally:
        server.should_exit = True
        if web and web.poll() is None:
            web.terminate()
            web.wait(timeout=10)
        api.join()
        STOP.unlink(missing_ok=True)


def main():
    import msvcrt

    global WEB, API
    parser = argparse.ArgumentParser()
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--web-port", type=int, default=WEB)
    parser.add_argument("--api-port", type=int, default=API)
    args = parser.parse_args()
    WEB, API = args.web_port, args.api_port
    if not (0 < WEB <= 65535 and 0 < API <= 65535 and WEB != API):
        raise LaunchError("Choose two different local ports between 1 and 65535.")
    DATA.mkdir(exist_ok=True)
    with (DATA / "desktop.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            if args.stop:
                STOP.touch()
            elif not ready():
                raise LaunchError("GraphSync is starting or stopping. Please wait a moment.")
            elif not args.no_browser:
                show_board()
            return
        if not args.stop:
            launch(not args.no_browser)


if __name__ == "__main__":
    windowless = sys.stderr is None
    if windowless:
        sys.stdout = sys.stderr = open(os.devnull, "w")
    try:
        main()
    except Exception as error:
        if not windowless:
            raise
        message = str(error) if isinstance(error, LaunchError) else "GraphSync could not start. Check the installation in README.md."
        ctypes.windll.user32.MessageBoxW(None, message, "GraphSync", 0x10)
