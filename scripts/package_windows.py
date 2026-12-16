"""Build the local Windows ZIP from tracked sources and pinned, installed runtimes."""

import base64
from hashlib import sha256
from importlib import metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".graphsync/release-cache"
OUTPUT = ROOT / ".graphsync/release"
NODE_VERSION = "26.12.1"
NODE_SHA = "1c63f1417e2e26d83ca9a9ec1d548524ab1305bc7209d90ebca56257ff0d84ed"
NODE_NOTICE_SHA = "8e603aa87c70d36e497004f0dec63111511cb61b7d65ace12e10ea791599286c"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True, encoding="utf8").strip()


def files(*names):
    for entry in git("ls-files", "-z", "--", *names).split("\0"):
        if entry:
            source = ROOT / entry
            if not source.resolve().is_relative_to(ROOT) or source.is_symlink():
                raise ValueError("Linked source path")
            yield source


def copy(source, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, dest)


def clean_env():
    allowed = {"SYSTEMROOT", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "PATH", "WINDIR",
               "COMSPEC", "PATHEXT", "PROGRAMFILES", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE"}
    return {k: v for k, v in os.environ.items() if k.upper() in allowed}


def web(node):
    inputs = list(files("frontend"))
    key = sha256()
    for path in inputs:
        key.update(path.relative_to(ROOT).as_posix().encode() + b"\0" + sha256(path.read_bytes()).digest())
    cache = CACHE / ("web-" + key.hexdigest()[:16])
    if (cache / "complete").is_file():
        return cache
    with TemporaryDirectory(prefix="gs-web-") as tmp:
        base = Path(tmp)
        for path in inputs:
            if path.is_relative_to(ROOT / "frontend"):
                copy(path, base / path.relative_to(ROOT / "frontend"))
        env = dict(clean_env(), GRAPHSYNC_PACKAGE="1", GRAPHSYNC_FIXTURES="0", NEXT_TELEMETRY_DISABLED="1")
        subprocess.run([str(node.with_name("npm.cmd")), "ci", "--prefer-offline", "--ignore-scripts",
                        "--no-fund", "--no-audit"], cwd=base, check=True, env=env, timeout=300)
        subprocess.run([str(node), "node_modules/next/dist/bin/next", "build"], cwd=base, check=True,
                       env=env, timeout=360)
        built = base / ".next"
        if not (built / "standalone/server.js").is_file():
            raise ValueError("Next standalone entry point was not produced")
        site = cache / "frontend"
        shutil.copytree(built / "standalone", site, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("*.map", ".env*", ".cache", "*.tsbuildinfo"))
        shutil.copytree(built / "static", site / ".next/static", dirs_exist_ok=True)
        if (base / "public").is_dir():
            shutil.copytree(base / "public", site / "public", dirs_exist_ok=True)
        # Compiled npm dependencies can have independent notices outside the runtime trace.
        modules = base / "node_modules"
        for path in modules.rglob("*"):
            if path.name.lower().startswith(("license", "licence", "notice", "copyright")) and path.is_file():
                copy(path, cache / "notices/npm" / path.relative_to(modules))
        (cache / "complete").write_text(key.hexdigest())
    return cache


def python_runtime(out):
    base = Path(sys.base_prefix)
    if sys.version_info[:3] != (3, 12, 16) or sys.maxsize < 2**32:
        raise RuntimeError("Build with the pinned Windows x64 Python 3.12.16 environment")
    target = out / "runtime/python"
    for name in ("python.exe", "pythonw.exe", "python3.dll", "python312.dll", "vcruntime140.dll",
                 "vcruntime140_1.dll", "LICENSE.txt"):
        copy(base / name, target / name)
    for binary in (base / "DLLs").iterdir():
        if binary.suffix in {".pyd", ".dll"} and not binary.name.startswith(("_test", "_ctypes_test", "_tk", "tcl", "tk")):
            copy(binary, target / "DLLs" / binary.name)
    excluded = {"site-packages", "test", "tests", "idlelib", "tkinter", "ensurepip", "turtledemo", "venv", "__pycache__"}
    for source in (base / "Lib").rglob("*.py"):
        rel = source.relative_to(base / "Lib")
        if not set(rel.parts).intersection(excluded) and not source.is_symlink():
            copy(source, target / "Lib" / rel)
    # Only packages in the locked core closure. Never include a developer's entire site-packages.
    packages = tomllib.loads((ROOT / "backend/uv.lock").read_text(encoding="utf8"))["package"]
    locked = {item["name"]: item for item in packages}
    pending = ["graphsync-backend"]
    required = set()
    while pending:
        name = pending.pop()
        if name in required:
            continue
        required.add(name)
        pending.extend(item["name"] for item in locked[name].get("dependencies", []))
    site = Path(sys.prefix) / "Lib/site-packages"
    for name in sorted(required - {"graphsync-backend"}):
        dist = metadata.distribution(name)
        if not dist.files or dist.version != locked[name]["version"]:
            raise RuntimeError(f"{name} installation does not match backend/uv.lock")
        for item in dist.files:
            if ".." in item.parts or item.name in {"direct_url.json", "uv_cache.json", "INSTALLER", "REQUESTED", "RECORD"}:
                continue
            source = Path(dist.locate_file(item)).resolve()
            if not source.is_relative_to(site.resolve()) or not item.hash or item.hash.mode != "sha256":
                raise ValueError(f"Unexpected runtime file for {name}")
            digest = base64.urlsafe_b64encode(sha256(source.read_bytes()).digest()).rstrip(b"=").decode()
            if digest != item.hash.value:
                raise ValueError(f"{name} file does not match its installed RECORD")
            copy(source, target / "Lib/site-packages" / item)
    (target / "python312._pth").write_text("DLLs\nLib\nLib\\site-packages\n", encoding="ascii")


def node_runtime(node, out):
    if sha256(node.read_bytes()).hexdigest() != NODE_SHA:
        raise RuntimeError(f"Install the pinned official Windows x64 Node {NODE_VERSION} to build this release.")
    copy(node, out / "runtime/node.exe")
    notice = CACHE / "node-LICENSE"
    if not notice.is_file():
        with urlopen(f"https://raw.githubusercontent.com/nodejs/node/v{NODE_VERSION}/LICENSE", timeout=20) as src:
            data = src.read(2_000_000)
        if sha256(data).hexdigest() != NODE_NOTICE_SHA:
            raise ValueError("Unexpected Node license hash")
        CACHE.mkdir(exist_ok=True, parents=True)
        notice.write_bytes(data)
    if sha256(notice.read_bytes()).hexdigest() != NODE_NOTICE_SHA:
        raise ValueError("Unexpected Node license hash")
    copy(notice, out / "notices/Node-LICENSE.txt")


def portable_file(source, rel, staging):
    data = source.read_bytes()
    if rel in {"frontend/server.js", "frontend/.next/required-server-files.json"}:
        # The traced Next server writes absolute paths for its temporary source root.
        # Resolve the JS config from its new directory and keep JSON metadata relative.
        absolute = json.dumps(staging).encode()
        replacement = b"dir" if rel == "frontend/server.js" else b'"."'
        data = data.replace(absolute, replacement)
        if absolute in data or b"gs-web-" in data:
            raise ValueError("Next runtime still refers to its staging folder")
    if rel.endswith(".cmd"):
        data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    return data


def build():
    if sys.platform != "win32":
        raise RuntimeError("Build this distribution on Windows x64")
    revision = git("rev-parse", "HEAD")
    sources = ["backend/app", "backend/pyproject.toml", "backend/uv.lock", "scripts/desktop.py",
               "Start GraphSync.cmd", "Stop GraphSync.cmd", "README.md", "THIRD_PARTY_NOTICES.md",
               "dependencies.lock.yaml", "docs/WINDOWS.md", "docs/CODEX.md", "docs/INTEGRATIONS.md",
               "docs/LOCAL_CLI.md", "docs/images/board.png"]
    if git("status", "--porcelain", "--", *sources, "frontend", "scripts/package_windows.py"):
        raise RuntimeError("Commit the release inputs so the ZIP matches its recorded revision")
    node = Path(shutil.which("node.exe"))
    OUTPUT.mkdir(parents=True, exist_ok=True)
    archive = OUTPUT / f"GraphSync-Windows-x64-{revision[:8]}.zip"
    with TemporaryDirectory(prefix="gs-runtime-") as tmp:
        runtime = Path(tmp)
        node_runtime(node, runtime)
        python_runtime(runtime)
        www = web(node)
        app = www / "frontend"
        staging = json.loads((app / ".next/required-server-files.json").read_bytes())["appDir"]
        if not Path(staging).is_absolute() or not Path(staging).name.startswith("gs-web-"):
            raise ValueError("Unexpected frontend build root")
        included = {p.relative_to(ROOT).as_posix(): p for p in files(*sources)}
        for base in (runtime, www):
            for file in base.rglob("*"):
                if not file.is_file() or file.name == "complete":
                    continue
                path = file.relative_to(base).as_posix()
                if (path in included or file.is_symlink() or file.name.startswith(".env")
                        or file.suffix.lower() in {".sqlite3", ".db", ".pem", ".key", ".pyc", ".log"}):
                    raise ValueError(f"Unexpected release path {path}")
                included[path] = file
        info = dict(revision=revision, node=NODE_VERSION, python=sys.version.split()[0],
                    web_build=(app / ".next/BUILD_ID").read_text().strip())
        partial = archive.with_suffix(".part")
        with ZipFile(partial, "w", compression=ZIP_DEFLATED, compresslevel=4) as z:
            for path, source in sorted(included.items()):
                z.writestr("GraphSync/" + path, portable_file(source, path, staging))
            z.writestr("GraphSync/release.json", json.dumps(info, indent=2) + "\n")
        partial.replace(archive)
    digest = sha256(archive.read_bytes()).hexdigest()
    archive.with_suffix(".zip.sha256").write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    print(f"{archive}\n{digest}\n{len(included)+1} files, {archive.stat().st_size:,} bytes")
    return archive



if __name__ == "__main__":
    build()
