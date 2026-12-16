"""Provision public dependencies separately from offline project execution."""

import base64
from dataclasses import dataclass, field
from hashlib import sha256
import io
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tomllib
from uuid import uuid4

from app.capabilities.read_source import ReadSourceArgs
from app.cognition.redaction import redact_excerpt
from app.ingestion.git_source import GitSource

from .local import Blocked, SetupBlocked, docker_environment, local_docker
from .preview import DEVICES, capture, web_root
from .verification import safe_output

MANIFESTS = {"package.json", "package-lock.json", "uv.lock", "pyproject.toml", "requirements.txt",
             "requirements-dev.txt", "pytest.ini", "setup.cfg", "setup.py", "playwright.config.ts"}
_SKIP = {"node_modules", "vendor", "dist", "build", "coverage", "__pycache__", "private", "venv", "target"}
_PUBLIC = re.compile(r"(?:@[a-z0-9._-]+/)?[a-z0-9][a-z0-9._-]*", re.I)
_VERSION = re.compile(r"[~^]?\d+(?:\.\d+){1,2}(?:-[a-z0-9.-]+)?", re.I)
_PIN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*(?:\[[a-zA-Z0-9_.,-]+\])?==[a-zA-Z0-9_.+-]+")
_LOCK_URL = re.compile(r"https://registry\.npmjs\.org/(?:@[a-z0-9_.-]+/)?[a-z0-9_.-]+/-/[a-z0-9_.+-]+\.tgz", re.I)


class CheckFailed(Blocked):
    def __init__(self, step, code, output, *, output_hash=None):
        super().__init__(f"{step} failed (exit {code}).")
        self.step = step
        self.code = code
        self.log_hash = output_hash or sha256(output.encode()).hexdigest()
        # Preserve full sanitized evidence in Trace. Keep embedded module bytes out of
        # the repair prompt so long data URLs cannot crowd out the failed assertion.
        visible = safe_output(output)[0]
        self.diagnostic = re.sub(r"[A-Za-z0-9+/]{256,}={0,2}", "[encoded data omitted]", visible)[-3000:]


@dataclass
class Plan:
    manifests: dict[str, str] = field(default_factory=dict)
    installs: list = field(default_factory=list)
    commands: list = field(default_factory=list)
    browser: bool = False
    preview: tuple[str, str] | None = None

    def add(self, directory, kind, *argv):
        self.commands.append((directory, kind, list(argv)))


def snapshot(root, sha):
    """Keep build-only inputs out of model context, host files and installer context."""
    git = GitSource(Path(root))
    entries = {}
    size = 0
    for item in git.tree(sha, (), max_bytes=4_000_000):
        path = item.path.decode(errors="replace")
        try:
            ReadSourceArgs(path=path)
        except ValueError:
            continue
        parts = path.split("/")
        if parts[-1].lower() == "skill.md" or any(p.startswith(".") or p.lower() in _SKIP for p in parts):
            continue
        if item.mode not in {b"100644", b"100755"} or item.size is None or "\ufffd" in path:
            if parts[-1] in MANIFESTS:
                raise SetupBlocked("Dependency files must be regular files.")
            continue
        if re.search(r"(^|[./_-])(credentials?|secrets?|passwords?|private_key)([./_-]|$)", path, re.I):
            continue
        size += item.size
        if size > 48_000_000 or item.size > 8_000_000 or len(entries) >= 8000:
            raise SetupBlocked("The offline project snapshot exceeds the sandbox limits.")
        entries[path] = item
    blobs = git.blobs(entries.values())
    return {p: blobs[e.oid] for p, e in entries.items()}


def _npm(plan, files, directory):
    manifest = json.loads(files[directory + "package.json"])
    if manifest.get("workspaces"):
        raise SetupBlocked("npm workspace linking requires a separate runner.")
    groups = {k: manifest[k] for k in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
              if manifest.get(k)}
    deps = {k: v for group in groups.values() for k, v in group.items()}
    if any(not _PUBLIC.fullmatch(k) or not _VERSION.fullmatch(v) for k, v in deps.items()):
        raise SetupBlocked("Only public npm registry dependencies with numeric versions are supported.")
    lock = directory + "package-lock.json"
    if lock in files:
        data = json.loads(files[lock])
        if data.get("lockfileVersion") not in (2, 3) or "" not in data["packages"]:
            raise SetupBlocked("Use an npm v2 or v3 lockfile.")
        for path, pkg in data["packages"].items():
            if not path:
                continue
            if (not path.startswith("node_modules/") or ".." in path.split("/") or pkg.get("link")
                    or not _LOCK_URL.fullmatch(pkg.get("resolved", ""))
                    or not re.fullmatch(r"sha(?:256|384|512)-[A-Za-z0-9+/=]+", pkg.get("integrity", ""))):
                raise SetupBlocked("Expected integrity-pinned public npm packages.")
        # Legacy v2 dependency trees can contain alternate resolutions.
        plan.manifests[lock] = json.dumps({"lockfileVersion": 3, "packages": data["packages"]})
    if deps or lock in files:
        plan.manifests[directory + "package.json"] = json.dumps(groups)
        plan.installs.append((directory, ["npm", "ci" if lock in files else "install", "--ignore-scripts",
                                          "--no-audit", "--no-fund", "--git=/bin/false",
                                          "--registry=https://registry.npmjs.org/"]))
    scripts = manifest.get("scripts", {})
    if "build" in scripts:
        plan.add(directory, "build", "npm", "run", "build")
    if "test" in scripts:
        plan.add(directory, "test", "npm", "test")
        plan.browser |= "playwright" in scripts["test"]
    else:
        tests = sorted(p[len(directory):] for p in files if p.startswith(directory)
                       and re.search(r"\.(?:test|spec)\.[cm]?[jt]s$", p))
        if tests:
            plan.add(directory, "test", "node", "--test", *("./" + p for p in tests))


def _python(plan, files, directory):
    config = directory + "pyproject.toml"
    lock = directory + "uv.lock"
    project = tomllib.loads(files.get(config, b"").decode())
    packages = []
    if lock in files:
        data = tomllib.loads(files[lock].decode())
        for pkg in data["package"]:
            if pkg["source"] not in ({"registry": "https://pypi.org/simple"}, {"virtual": "."}, {"editable": "."}):
                raise SetupBlocked("Only public PyPI wheels are supported.")
            for artifact in pkg.get("wheels", []) + ([pkg["sdist"]] if "sdist" in pkg else []):
                if (not re.fullmatch(r"https://files\.pythonhosted\.org/packages/[a-zA-Z0-9_.+/-]+", artifact["url"])
                        or not re.fullmatch("sha256:[a-f0-9]{64}", artifact["hash"])):
                    raise SetupBlocked("Expected hash-pinned public Python packages.")
        if config not in files or project.get("tool", {}).get("uv", {}).keys() - {"package"}:
            raise SetupBlocked("Custom uv configuration is unavailable in isolated builds.")
        plan.manifests[config] = files[config].decode()
        plan.manifests[lock] = files[lock].decode()
        plan.installs.append((directory, ["uv", "sync", "--frozen", "--no-install-project", "--no-build",
                                           "--no-config", "--python", "/usr/local/bin/python3"]))
    else:
        packages.extend(project.get("project", {}).get("dependencies", []))
        for filename in ("requirements.txt", "requirements-dev.txt"):
            for line in files.get(directory + filename, b"").decode().splitlines():
                value = line.partition("#")[0].strip()
                if value:
                    packages.append(value)
        plan.installs.append((directory, ["uv", "venv", "--no-config", "--python", "/usr/local/bin/python3"]))
    if "build-system" in project:
        packages.extend(project["build-system"]["requires"])
        plan.add(directory, "build", "uv", "build", "--wheel", "--no-build-isolation", "--offline")
    else:
        plan.add(directory, "build", ".venv/bin/python", "-m", "compileall", "-q", "-x", r"(/|^)(\.venv|node_modules)/", ".")
    if packages:
        if any(not _PIN.fullmatch(pkg) for pkg in packages):
            raise SetupBlocked("Python requirements must use package==version pins or a uv lockfile.")
        plan.installs.append((directory, ["uv", "pip", "install", "--no-config", "--only-binary", ":all:",
                                           "--python", ".venv/bin/python", *sorted(set(packages))]))
    tests = [p for p in files if p.startswith(directory) and re.search(r"(^|/)(test_.*|[^/]+_test)\.py$", p)]
    if tests:
        if ("pytest" in project.get("tool", {}) or directory + "pytest.ini" in files
                or any(pkg.lower().startswith("pytest==") for pkg in packages)
                or (lock in files and any(pkg["name"] == "pytest" for pkg in data["package"]))):
            plan.add(directory, "test", ".venv/bin/python", "-m", "pytest", "-q")
        else:
            start = "tests" if any(p.startswith(directory + "tests/") for p in tests) else "."
            plan.add(directory, "test", ".venv/bin/python", "-B", "-m", "unittest", "discover", "-s", start)


def discover(files):
    plan = Plan(preview=web_root(files))
    dirs = sorted({path.rpartition("/")[0] + ("/" if "/" in path else "") for path in files
                   if PurePosixPath(path).name in ("package.json", "pyproject.toml", "requirements.txt", "uv.lock")})
    if any(not re.fullmatch(r"[a-zA-Z0-9._/+@ -]*", name) or ".." in name.split("/") for name in dirs):
        raise SetupBlocked("Use canonical package directory names.")
    if len(dirs) > 12:
        raise SetupBlocked("Too many package roots for one run.")
    try:
        for directory in dirs:
            if directory + "package.json" in files:
                _npm(plan, files, directory)
            if any(directory + name in files for name in ("pyproject.toml", "requirements.txt", "uv.lock")):
                _python(plan, files, directory)
    except Blocked:
        raise
    except (ValueError, KeyError, TypeError, AttributeError):
        raise SetupBlocked("Invalid or unsupported dependency manifest.") from None
    plan.commands.sort(key=lambda item: item[1] != "build")
    if any(redact_excerpt(value)[1] for value in plan.manifests.values()):
        raise SetupBlocked("Sensitive values cannot be included in dependency metadata.")
    return plan


# No checkout is passed to Docker build. Only validated dependency metadata is staged.
_INSTALL = """
const fs = require('node:fs');
const {spawnSync} = require('node:child_process');
const jobs = JSON.parse(fs.readFileSync('/tmp/jobs.json'));
for (const [dir, args] of jobs) {
  const cwd = dir || '.';
  fs.mkdirSync(cwd, {recursive:true});
  const r = spawnSync(args[0], args.slice(1), {cwd, stdio:'inherit', timeout:240000});
  if (r.status !== 0) process.exit(r.status || 1);
}
"""


def build_context(plan):
    base = Path(__file__).with_name("runner.Dockerfile").read_text()
    dockerfile = base + "\nFROM " + ("browser" if plan.browser or plan.preview else "base")
    if plan.preview:
        dockerfile += """
RUN npm install --prefix /opt/graphsync --offline --no-audit --no-fund --ignore-scripts playwright-core@1.65.1
COPY preview.cjs /opt/graphsync/preview.cjs
"""
    dockerfile += """
USER node
ENV HOME=/tmp NPM_CONFIG_CACHE=/tmp/npm UV_CACHE_DIR=/tmp/uv
COPY --chown=node:node deps/ /work/
COPY jobs.json install.cjs /tmp/
RUN node /tmp/install.cjs
"""
    entries = {"Dockerfile": dockerfile, "install.cjs": _INSTALL, "jobs.json": json.dumps(plan.installs),
               "deps/.graphsync-install": ""}
    if plan.preview:
        entries["preview.cjs"] = Path(__file__).with_name("preview.cjs").read_text(encoding="utf-8")
    entries.update({"deps/" + name: value for name, value in plan.manifests.items()})
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name, value in sorted(entries.items()):
            content = value.encode()
            info = tarfile.TarInfo(name)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
    return stream.getvalue()


def provision(docker, plan):
    context = build_context(plan)
    tag = "graphsync-project:" + sha256(context).hexdigest()
    env = docker_environment()

    def inspect():
        result = subprocess.run([*docker, "image", "inspect", "--format", "{{.Id}}", tag],
                                capture_output=True, timeout=15, env=env)
        image = result.stdout.decode().strip()
        return image if not result.returncode and re.fullmatch("sha256:[a-f0-9]{64}", image) else None

    image = inspect()
    if not image:
        result = subprocess.run([*docker, "build", "--load", "--progress=plain", "--tag", tag, "-"], input=context,
                                capture_output=True, timeout=600, env=env)
        image = inspect()
        if result.returncode or not image:
            raise SetupBlocked("Dependency setup failed. Check the committed lockfiles, Docker and public registry access.")
    return image


# Project code is introduced only in a fresh container with no external network.
_RUN = r"""
const fs = require('node:fs');
const path = require('node:path');
const {spawnSync} = require('node:child_process');
const {files, jobs, preview, devices} = JSON.parse(fs.readFileSync(0, 'utf8'));
for (const [name, data] of files) {
  const dest = path.resolve('/work', name);
  if (!dest.startsWith('/work/')) process.exit(125);
  fs.mkdirSync(path.dirname(dest), {recursive:true});
  if (fs.existsSync(dest)) fs.unlinkSync(dest);
  fs.writeFileSync(dest, Buffer.from(data, 'base64'), {flag:'wx'});
}
const report = [];
let budget = 1000000;
for (const [dir, kind, args] of jobs) {
  const cwd = path.resolve('/work', dir);
  const env = {...process.env, PATH:cwd+'/.venv/bin:'+process.env.PATH};
  if (fs.existsSync('/work/backend/.venv/bin/python'))
    env.GRAPHSYNC_TEST_PYTHON = '/work/backend/.venv/bin/python';
  const start = Date.now();
  const r = spawnSync(args[0],args.slice(1),{cwd,env,timeout:240000,killSignal:'SIGKILL',maxBuffer:4194304});
  const output = (r.stdout || '') + '\n' + (r.stderr || '');
  let code = r.status ?? (r.error?.code === 'ETIMEDOUT' ? 124 : 125);
  if (kind === 'test' && (/Ran 0 tests?\b/.test(output) || /^# tests 0$/m.test(output))) code = 1;
  const size = Buffer.byteLength(output);
  const truncated = size > budget;
  if (!truncated) budget -= size;
  report.push({code,ms:Date.now()-start,output:truncated ? '' : output,truncated,
    hash:require('node:crypto').createHash('sha256').update(output).digest('hex')});
  if (code) break;
}
if (preview && report.every(step => step.code === 0)) {
  const start = Date.now();
  const result = spawnSync(process.execPath, ['/opt/graphsync/preview.cjs', JSON.stringify(preview),
    JSON.stringify(devices)], {timeout:65000,killSignal:'SIGKILL',maxBuffer:9500000});
  let frames = null;
  try { if (result.status === 0) frames = JSON.parse(result.stdout); } catch {}
  process.stdout.write(JSON.stringify({report,frames,ms:Date.now()-start}));
} else {
  process.stdout.write(JSON.stringify(report));
}
"""


def run_project(files, plan, image, docker, *, trace=None, preview_only=False):
    if preview_only and (not plan.preview or trace is None):
        raise SetupBlocked("This revision has no supported web preview.")
    if not preview_only and not any(kind == "test" for _, kind, _ in plan.commands):
        raise SetupBlocked("No supported project tests found. Add an npm test script or a Python or Node test.")
    payload = json.dumps({"files": [(p, base64.b64encode(data).decode()) for p, data in sorted(files.items())],
                          "jobs": plan.commands, "preview": plan.preview if trace is not None else None,
                          "devices": DEVICES}).encode()
    container = "graphsync-project-" + uuid4().hex
    try:
        result = subprocess.run([*docker, "run", "--rm", "--pull=never", "--name", container, "-i",
                                 "--network=none", "--user=1000:1000", "--cap-drop=ALL",
                                 "--security-opt=no-new-privileges", "--memory=4g", "--cpus=3", "--pids-limit=512",
                                 "--shm-size=512m", "--log-driver=none", "-e", "UV_OFFLINE=1",
                                 "-e", "npm_config_offline=true", "-e", "HOME=/tmp", "--entrypoint=node",
                                 image, "-e", _RUN], input=payload, capture_output=True, timeout=600, env=docker_environment())
    except subprocess.TimeoutExpired:
        subprocess.run([*docker, "rm", "-f", container], capture_output=True, timeout=12, env=docker_environment())
        raise SetupBlocked("The isolated build and tests exceeded ten minutes.") from None
    if result.returncode or len(result.stdout) > 16_000_000:
        raise SetupBlocked("The isolated build container stopped. Check Docker resources.")
    try:
        response = json.loads(result.stdout)
        reports = response.get("report") if isinstance(response, dict) else response
        if (not isinstance(reports, list) or (not reports and not preview_only) or len(reports) > len(plan.commands)
                or any(not isinstance(r, dict) or type(r.get("code")) is not int or not 0 <= r["code"] <= 255
                       or type(r.get("ms")) is not int or not 0 <= r["ms"] <= 600_000
                       or not isinstance(r.get("output"), str) or type(r.get("truncated", False)) is not bool
                       or not isinstance(r.get("hash"), str) or not re.fullmatch("[a-f0-9]{64}", r["hash"])
                       or (r.get("truncated") and r["output"])
                       or (not r.get("truncated") and sha256(r["output"].encode()).hexdigest() != r["hash"])
                       for r in reports)):
            raise ValueError
    except (ValueError, RecursionError):
        raise SetupBlocked("The isolated runner returned invalid check evidence.") from None
    evidence = []
    inputs = fingerprint(files)
    if trace is not None:
        trace.inputs = inputs
    for (directory, kind, argv), report in zip(plan.commands, reports):
        step = (directory.rstrip("/") or "root") + " · " + " ".join(argv)
        if trace is not None:
            trace.add(step, kind, report["code"], report["output"], duration_ms=report["ms"], image=image,
                      output_sha256=report["hash"], truncated=report.get("truncated", False))
        if report["code"]:
            raise CheckFailed(step, report["code"], report["output"], output_hash=report["hash"])
        evidence.append(dict(step=step, kind=kind, exit_code=0, image=image, duration_ms=report["ms"],
                             output_sha256=report["hash"], inputs=inputs))
    if len(reports) != len(plan.commands):
        raise SetupBlocked("The build did not return a complete check report.")
    if trace is not None and plan.preview:
        ms = response.get("ms") if isinstance(response, dict) else None
        valid = type(ms) is int and 0 <= ms <= 90_000
        capture(trace, response.get("frames") if valid else None, ms if valid else None)
    test_sources = []
    for directory, kind, argv in plan.commands:
        if kind == "test":
            if argv[0] in {"node", "npm"}:
                test_sources.append(directory + "package.json")
            else:
                test_sources.append(next(directory + name for name in ("pyproject.toml", "requirements.txt")
                                         if directory + name in files))
    return test_sources, evidence


def fingerprint(files):
    pairs = sorted((path, sha256(value).hexdigest()) for path, value in files.items())
    return sha256(json.dumps(pairs).encode()).hexdigest()


def project_suite(root, sha, changes, progress, *, trace=None):
    files = snapshot(root, sha)
    files.update({p: text.encode() for p, text in changes.items()})
    plan = discover(files)
    if not plan.commands and not plan.installs:
        return None
    if not any(kind == "test" for _, kind, _ in plan.commands):
        raise CheckFailed("Test discovery", 1, "No runnable tests. Add a Python unittest or a node:test regression test.")
    progress("Preparing isolated dependencies")
    try:
        with local_docker() as docker:
            image = provision(docker, plan)
            progress("Running project build and tests")
            return run_project(files, plan, image, docker, trace=trace)
    except (OSError, subprocess.SubprocessError):
        raise SetupBlocked("Docker setup or project execution was unavailable or timed out.") from None


def preview_only(files, trace, progress):
    """Render a supported revision without running the test suite a second time."""
    plan = discover(files)
    if not plan.preview:
        return
    plan.commands = [job for job in plan.commands if job[1] == "build"]
    progress("Capturing browser evidence")
    try:
        with local_docker() as docker:
            run_project(files, plan, provision(docker, plan), docker, trace=trace, preview_only=True)
    except (OSError, subprocess.SubprocessError, CheckFailed):
        raise SetupBlocked("Could not build the browser evidence safely.") from None
