"""Runs inside the network-disabled CLI image. Only the inference exchange crosses stdio."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        if self.path != endpoint or not 0 < length <= 262144 or self.server.used:
            self.send_error(403)
            return
        request = json.loads(self.rfile.read(length))
        messages = request.get("input", request.get("messages", []))
        # Do not consume the one-call budget for title generation or summaries.
        def contains(value):
            if isinstance(value, str):
                return prompt in value
            if isinstance(value, list):
                return any(contains(item) for item in value)
            return isinstance(value, dict) and contains(value.get("text"))

        if not any(m.get("role") == "user" and contains(m.get("content")) for m in messages):
            self.send_error(403)
            return
        self.server.used = True
        print(json.dumps({"request": request}), flush=True)
        payload = base64.b64decode(sys.stdin.buffer.readline(1048576), validate=False)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def command(harness, url):
    if harness == "codex":
        Path("schema.json").write_text(json.dumps(spec["schema"]))
        return ["codex", "exec", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config",
                "--sandbox", "read-only", "-c", 'model_provider="graphsync"',
                "-c", 'model_providers.graphsync={name="GraphSync",base_url="' + url + '",wire_api="responses"}',
                "-c", 'approval_policy="never"', "-m", model, "--output-schema", "schema.json",
                "-o", "answer.json", "-"]
    config = {
        "enabled_providers": ["graphsync"], "permission": {"*": "deny"}, "share": "disabled",
        "provider": {"graphsync": {"npm": "@ai-sdk/openai-compatible", "name": "GraphSync",
                                  "options": {"baseURL": url, "apiKey": "local-only"},
                                  "models": {model: {"name": model, "tool_call": False}}}},
    }
    os.environ.update(OPENCODE_CONFIG_CONTENT=json.dumps(config), OPENCODE_DISABLE_AUTOUPDATE="true",
                      OPENCODE_DISABLE_MODELS_FETCH="true", OPENCODE_DISABLE_DEFAULT_PLUGINS="true")
    return ["opencode", "run", "--title", "GraphSync proposal", "--format", "json", "--model", "graphsync/" + model]


if __name__ == "__main__":
    spec = json.loads(sys.stdin.buffer.readline(65536))
    harness, model, prompt = spec["harness"], spec["model"], spec["prompt"]
    endpoint = "/v1/responses" if harness == "codex" else "/v1/chat/completions"
    with HTTPServer(("127.0.0.1", 0), Provider) as http:
        http.used = False
        Thread(target=http.serve_forever, daemon=True).start()
        argv = command(harness, "http://127.0.0.1:" + str(http.server_port) + "/v1")
        result = subprocess.run(argv, input=prompt.encode(), capture_output=True, timeout=155)
        if result.returncode or not http.used:
            print(json.dumps({"failure": result.returncode, "requested": http.used}), flush=True)
            sys.exit(1)
        if harness == "codex":
            answer = Path("answer.json").read_text()
        else:
            events = [json.loads(line) for line in result.stdout.splitlines()]
            if any(e.get("type") in {"error", "tool_use"} for e in events):
                sys.exit(1)
            answer = "".join(e["part"]["text"] for e in events if e["type"] == "text")
        print(json.dumps({"answer": answer}), flush=True)
