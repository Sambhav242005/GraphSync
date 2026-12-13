"""A bounded stdio connection to the installed Codex app server."""

from contextlib import ExitStack
import json
import os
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
READ_TOOL = dict(type="function", name="read_source", description="Read a listed file in the current candidate.",
                 inputSchema={"type": "object", "properties": {"path": {"type": "string"}},
                              "additionalProperties": False, "required": ["path"]})


class _Server:
    def __init__(self, executable, cwd, env, servers=(), *, disabled=DISABLED):
        flags = [item for feature in disabled for item in ("--disable", feature)]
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
            raise Blocked("Codex session disconnected") from None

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
            raise Blocked("Codex session disconnected")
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


class CodexSession(ExitStack):
    """Open lazily after checking the prompt. Never share a thread across attempts."""

    def __init__(self, *, routing=False):
        super().__init__()
        self.routing = routing
        self.model = None
        self.thread_id = None
        self.read_source = None
        self.reads = 0
        self.total_tokens = None

    def start(self, env, instructions):
        executable = shutil.which("codex.exe" if os.name == "nt" else "codex")
        if not executable:
            raise Blocked("Install the native Codex client and sign in with ChatGPT.")
        cwd = self.enter_context(TemporaryDirectory())
        servers = ()
        disabled = (*DISABLED, "code_mode_host") if self.routing else DISABLED
        for _ in range(2):
            server = self.enter_context(_Server(executable, cwd, env, servers, disabled=disabled))
            config = server.request("config/read", {})["config"]
            servers = [name for name, spec in (config.get("mcp_servers") or {}).items()
                       if spec.get("enabled") is not False]
            if not servers:
                break
            server.close()
        if servers or config["web_search"] != "disabled" or any(
                config["features"].get(key) is not False for key in disabled):
            raise Blocked("Codex could not isolate the session. Check the installed client version.")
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
        result = server.request("thread/start", dict(
            **options,
            cwd=cwd, ephemeral=True, sandbox="read-only", approvalPolicy="never", modelProvider="openai",
            environments=[], baseInstructions=instructions, dynamicTools=[READ_TOOL] if self.read_source else [],
        ))
        if (result["sandbox"] != {"type": "readOnly", "networkAccess": False}
                or result["approvalPolicy"] != "never" or result["modelProvider"] != "openai"
                or result.get("instructionSources")):
            raise Blocked("Codex did not confirm restricted session settings.")
        self.model = result["model"]
        if self.routing and self.model != options["model"]:
            raise Blocked("Codex changed the requested decision model")
        self.thread_id = str(UUID(result["thread"]["id"]))
        self.server = server

    def turn(self, env, instructions, body, schema):
        checkpoint()
        if self.thread_id is None:
            self.start(env, instructions)
        checkpoint()
        self.total_tokens = None
        result = self.server.request("turn/start", dict(
            **({"effort": "low"} if self.routing else {}),
            threadId=self.thread_id, input=[dict(type="text", text=body)], outputSchema=schema,
        ))
        turn_id = result["turn"]["id"]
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
                self.server.send({"id": event["id"], "result": {
                    "success": True, "contentItems": [{"type": "inputText", "text": text}]}})
            elif current and method == "thread/tokenUsage/updated" and params.get("turnId") == turn_id:
                usage = params.get("tokenUsage")
                totals = usage.get("total") if isinstance(usage, dict) else None
                count = totals.get("totalTokens") if isinstance(totals, dict) else None
                if type(count) is int and 0 <= count < 2**53:
                    self.total_tokens = count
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
                return answer
