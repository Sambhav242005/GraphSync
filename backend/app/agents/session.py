"""A bounded stdio connection to the installed Codex app server."""

from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic
from uuid import UUID

from .control import checkpoint
from .local import Blocked


DISABLED = ("shell_tool", "unified_exec", "shell_snapshot", "multi_agent", "apps", "plugins", "hooks",
            "computer_use", "image_generation", "view_image", "browser_use", "code_mode", "code_mode_only",
            "config_tools", "memories", "goals")
READ_TOOL = dict(type="function", name="read_source", description="Read the selected excerpt of a missing listed file.",
                 inputSchema={"type": "object", "properties": {"path": {"type": "string"}},
                              "additionalProperties": False, "required": ["path"]})


class Disconnected(Blocked):
    """The local App Server stopped while handling a turn."""


def _skill_override(paths):
    # Per-process TOML only. Never call skills/config/write or change the account.
    items = ["{path=" + json.dumps(path, ensure_ascii=False) + ",enabled=false}" for path in sorted(paths)]
    override = "skills.config=[" + ",".join(items) + "]"
    if len(override.encode()) > 24_000:
        raise Blocked("The local skill catalog exceeds the Codex isolation limit.")
    return override


class _Server:
    def __init__(self, executable, cwd, env, servers=(), *, disabled=DISABLED, skill_paths=()):
        flags = [item for feature in disabled for item in ("--disable", feature)]
        flags.extend(["-c", "features.skip_host_skill_discovery=true"])
        if skill_paths:
            flags.extend(["-c", _skill_override(skill_paths)])
        for name in servers:
            if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
                raise Blocked("Cannot isolate configured Codex tools")
            flags.extend(["-c", f"mcp_servers.{name}.enabled=false"])
        self.process = subprocess.Popen(
            [executable, "app-server", "--stdio", "-c", 'web_search="disabled"', *flags], cwd=cwd, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.messages = queue.Queue(maxsize=256)
        self.sequence = 0
        self.reader = Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            while line := self.process.stdout.readline(1048577):
                if len(line) > 1048576:
                    break
                self.messages.put(json.loads(line), timeout=1)
        except (ValueError, OSError, RecursionError, queue.Full):
            pass
        finally:
            try:
                self.messages.put(None, timeout=1)
            except queue.Full:
                pass

    def send(self, message):
        try:
            self.process.stdin.write(json.dumps(message).encode() + b"\n")
            self.process.stdin.flush()
        except (OSError, ValueError):
            raise Disconnected("Codex session disconnected") from None

    def receive(self, deadline):
        while True:
            checkpoint()
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise Blocked("Codex session timed out")
            try:
                message = self.messages.get(timeout=min(remaining, 0.25))
                break
            except queue.Empty:
                continue
        if not isinstance(message, dict):
            raise Disconnected("Codex session disconnected")
        return message

    def request(self, method, params, timeout=20):
        self.sequence += 1
        identifier = self.sequence
        self.send(dict(id=identifier, method=method, params=params))
        deadline = monotonic() + timeout
        while True:
            message = self.receive(deadline)
            if "method" in message and "id" in message:
                raise Blocked("Codex requested an unavailable capability")
            if message.get("id") == identifier:
                if "error" in message:
                    raise Blocked("Codex rejected the session request")
                return message["result"]

    def host_skills(self, cwd):
        """Verify the effective catalog for the exact temporary session directory."""
        try:
            result = self.request("skills/list", dict(cwds=[cwd], forceReload=True))
            entry, = result["data"]
            if Path(entry["cwd"]) != Path(cwd) or entry["errors"] != [] or not isinstance(entry["skills"], list):
                raise ValueError
            paths = set()
            enabled = False
            for skill in entry["skills"]:
                path = skill["path"]
                if (not isinstance(path, str) or not path or any(ord(c) < 32 or ord(c) == 127 for c in path)
                        or type(skill["enabled"]) is not bool):
                    raise ValueError
                # Overriding the array must also keep already-disabled skills disabled.
                paths.add(path)
                enabled |= skill["enabled"]
            return tuple(sorted(paths)) if enabled else ()
        except (KeyError, TypeError, ValueError, Blocked):
            raise Blocked("Cannot verify Codex host skill isolation.") from None

    def initialize(self):
        self.request("initialize", {"capabilities": {"experimentalApi": True},
                                    "clientInfo": {"name": "graphsync", "version": "0.1.0"}})
        self.send({"method": "initialized", "params": {}})

    def close(self):
        if self.process.stdin.closed:
            return
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
        self.reader.join(timeout=2)
        if not self.reader.is_alive():
            self.process.stdout.close()

    def __enter__(self):
        try:
            self.initialize()
            return self
        except BaseException:
            self.close()
            raise

    def __exit__(self, *_):
        self.close()


def coding_model():
    name = os.getenv("GRAPHSYNC_CODEX_MODEL", "").strip()
    if name and not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,95}", name):
        raise Blocked("Invalid local Codex model name.")
    return name


def token_breakdown(totals):
    """Validate cumulative server counters without treating missing cache data as zero."""
    inputs, cached, outputs, total = (totals.get(k) for k in (
        "inputTokens", "cachedInputTokens", "outputTokens", "totalTokens"))
    if (not all(type(v) is int and 0 <= v < 2**53 for v in (inputs, cached, outputs, total))
            or cached > inputs or inputs + outputs != total):
        return None
    return dict(input_tokens=inputs, cached_input_tokens=cached, output_tokens=outputs, total_tokens=total,
                uncached_input_plus_output=total - cached)


class CodexSession(ExitStack):
    """Open lazily after checking the prompt. Only resume a pinned thread belonging to the same task."""

    def __init__(self, *, routing=False):
        super().__init__()
        self.routing = routing
        self.resume = None
        self.persist = None
        self.turn_id = None
        self.restored = None
        self.replayed = False
        self.identity = None
        self.model = None
        self.effort = "low" if routing else None
        self.thread_id = None
        self.read_source = None
        self.reads = 0
        self.total_tokens = None
        self.usage = None
        self.first_turn_usage = None

    def start(self, env, instructions):
        executable = shutil.which("codex.exe" if os.name == "nt" else "codex")
        if not executable:
            raise Blocked("Install the native Codex client and sign in with ChatGPT.")
        cwd = self.enter_context(TemporaryDirectory())
        servers, skill_paths = (), ()
        no_tools = self.routing or (self.persist is not None and self.read_source is None)
        disabled = (*DISABLED, "code_mode_host") if no_tools else DISABLED
        for _ in range(3):
            server = self.enter_context(_Server(executable, cwd, env, servers, disabled=disabled,
                                                skill_paths=skill_paths))
            config = server.request("config/read", {})["config"]
            active = [name for name, spec in (config.get("mcp_servers") or {}).items()
                      if spec.get("enabled") is not False]
            if active:
                if servers:
                    raise Blocked("Codex could not isolate MCP servers.")
                servers = active
            else:
                if config["web_search"] != "disabled" or any(
                        config["features"].get(key) is not False for key in disabled):
                    raise Blocked("Codex could not isolate the session. Check the installed client version.")
                catalog = server.host_skills(cwd)
                if not catalog:
                    break
                if skill_paths:
                    raise Blocked("Codex could not isolate host skills.")
                skill_paths = catalog
            server.close()
        else:
            raise Blocked("Codex could not isolate the session.")
        account = server.request("account/read", {}).get("account")
        if not account or account.get("type") != "chatgpt":
            raise Blocked("Sign in to Codex with ChatGPT on this computer")
        options = {}
        if self.routing:
            models = server.request("model/list", {})["data"]
            # A separate, low-effort model is required. Never silently bill the coding model.
            options["model"] = next((m["model"] for m in models if not m["isDefault"]
                                     and m["model"].endswith(("-mini", "-luna"))
                                     and any(e["reasoningEffort"] == "low" for e in m["supportedReasoningEfforts"])), None)
            if not options["model"] or self.read_source:
                raise Blocked("No compatible restricted decision model")
        else:
            # Only the local operator can choose a coding profile. Repository
            # content and model replies never supply configuration options.
            requested = coding_model()
            effort = os.getenv("GRAPHSYNC_CODEX_EFFORT", "").strip()
            if effort and effort not in {"minimal", "low", "medium", "high", "xhigh", "max", "ultra"}:
                raise Blocked("Invalid local Codex reasoning effort.")
            if self.resume:
                if requested and requested != self.resume["model"]:
                    raise Blocked("The configured Codex model differs from the interrupted session.")
                if effort and effort != self.resume.get("effort"):
                    raise Blocked("The configured reasoning effort differs from the interrupted session.")
                requested = self.resume["model"]
                effort = self.resume.get("effort")
            if requested:
                options["model"] = requested
            if effort:
                self.effort = effort
                options["config"] = {"model_reasoning_effort": effort}
        if self.persist:
            if self.routing or not account.get("email"):
                raise Blocked("Cannot establish the Codex account for durable execution.")
            self.identity = sha256(account["email"].encode()).hexdigest()
        params = dict(**options, cwd=cwd, sandbox="read-only", approvalPolicy="never", modelProvider="openai",
                      baseInstructions=instructions)
        if self.resume:
            if not self.persist or self.identity != self.resume["identity"]:
                raise Blocked("The saved Codex account changed. Retry using the original account.")
            result = server.request("thread/resume", dict(
                **params, threadId=self.resume["thread"], excludeTurns=True))
        else:
            result = server.request("thread/start", dict(
                **params, ephemeral=not self.persist, environments=[],
                dynamicTools=[READ_TOOL] if self.read_source else []))
        if (result["sandbox"] != {"type": "readOnly", "networkAccess": False}
                or result["approvalPolicy"] != "never" or result["modelProvider"] != "openai"
                or result.get("instructionSources")):
            raise Blocked("Codex did not confirm restricted session settings.")
        self.model = result["model"]
        if "model" in options and self.model != options["model"]:
            raise Blocked("Codex changed the requested model.")
        if not self.routing and self.effort and result.get("reasoningEffort") != self.effort:
            raise Blocked("Codex did not confirm the requested reasoning effort.")
        self.thread_id = str(UUID(result["thread"]["id"]))
        self.server = server
        if self.resume:
            if self.thread_id != self.resume["thread"] or self.model != self.resume["model"]:
                raise Blocked("Codex resumed a different thread or model.")
            turns = server.request("thread/turns/list", dict(
                threadId=self.thread_id, limit=1, sortDirection="desc", itemsView="full"))["data"]
            latest = turns[0] if turns else None
            if (latest and latest["id"]) != self.resume["turn_id"]:
                raise Blocked("Codex thread changed outside GraphSync. Review it before retrying.")
            if self.resume.get("followup") and (not latest or latest["status"] != "completed"):
                raise Blocked("The reviewed Codex turn is no longer complete.")
            if latest and latest["status"] not in ("completed", "interrupted"):
                raise Blocked("The previous Codex turn is active or failed. Check the thread before retrying.")
            if latest and latest["status"] == "completed" and self.resume["pending"]:
                answers = [i["text"] for i in latest["items"] if i["type"] == "agentMessage"
                           and i.get("phase") != "commentary"]
                if not answers or len(answers[-1].encode()) > 65536:
                    raise Blocked("Saved Codex turn is incomplete.")
                self.restored = answers[-1]
            self.turn_id = self.resume["turn_id"]

    def turn(self, env, instructions, body, schema):
        checkpoint()
        if self.persist and self.restored is None:
            # One UTF-8 byte per token is a conservative ceiling for supplied text.
            # Provider-added context and output are accounted separately by the server.
            size = len((instructions + body + json.dumps(schema)).encode())
            if self.read_source:
                size += len(json.dumps(READ_TOOL).encode())
            if size > 32_768 or (self.total_tokens or 0) >= 64_000:
                raise Blocked("Codex worker input or session budget exhausted.")
        if self.thread_id is None:
            self.start(env, instructions)
        checkpoint()
        self.replayed = self.restored is not None
        if self.replayed:
            answer, self.restored = self.restored, None
            return answer
        self.total_tokens = None
        self.usage = None
        if self.persist:
            self.persist(False)
        first_turn = self.turn_id is None and self.resume is None
        result = self.server.request("turn/start", dict(
            **({"effort": self.effort} if self.effort else {}),
            threadId=self.thread_id, environments=[], input=[dict(type="text", text=body)],
            **({"outputSchema": schema} if schema is not None else {}),
        ))
        turn_id = self.turn_id = result["turn"]["id"]
        if self.persist:
            self.persist(True)
        deadline = monotonic() + (30 if self.routing else 180)
        answer = None
        while True:
            event = self.server.receive(deadline)
            method = event.get("method")
            params = event.get("params") or {}
            current = params.get("threadId") == self.thread_id
            if "id" in event:
                if (not current or method != "item/tool/call" or params.get("turnId") != turn_id
                        or not self.read_source or params.get("tool") != "read_source" or params.get("namespace")
                        or self.reads >= 24):
                    raise Blocked("Codex requested an unavailable capability")
                self.reads += 1
                text = self.read_source(params["arguments"])
                if self.persist:
                    self.persist(True)
                self.server.send({"id": event["id"], "result": {
                    "success": True, "contentItems": [{"type": "inputText", "text": text}]}})
            elif current and method == "thread/tokenUsage/updated" and params.get("turnId") == turn_id:
                usage = params.get("tokenUsage")
                totals = usage.get("total") if isinstance(usage, dict) else None
                count = totals.get("totalTokens") if isinstance(totals, dict) else None
                if type(count) is int and 0 <= count < 2**53:
                    self.total_tokens = count
                    self.usage = token_breakdown(totals)
            elif current and method == "item/completed" and params.get("turnId") == turn_id:
                item = params["item"]
                if item["type"] == "agentMessage" and item.get("phase") != "commentary":
                    answer = item["text"]
                elif item["type"] in {"commandExecution", "fileChange", "mcpToolCall", "webSearch"}:
                    raise Blocked("Unexpected activity in the restricted Codex session")
            elif current and method == "turn/completed" and params["turn"]["id"] == turn_id:
                if params["turn"]["status"] != "completed":
                    raise Blocked("Codex turn failed. Check sign-in, account limits and connectivity.")
                limit = 1024 if self.routing else 65536
                if not isinstance(answer, str) or len(answer.encode()) > limit:
                    raise Blocked("Codex returned no usable proposal")
                # Missing initial counters must stay unknown even if a repair reports usage.
                if first_turn:
                    self.first_turn_usage = self.usage
                if self.persist:
                    self.persist(True)
                return answer
