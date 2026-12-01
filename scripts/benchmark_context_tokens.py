"""Compare full-file and GraphSync context on three pinned p-limit source questions.

Run with Python, a registered and indexed p-limit project, and GRAPHSYNC_API_TOKEN.
Pass the checkout, GraphSync project UUID, snapshot UUID, and output JSON path.
"""
import argparse
import json
import os
import subprocess
from time import perf_counter
from pathlib import Path
from urllib.request import Request, urlopen

COMMIT = "a8a6fbec4e0e866d6d779b10889bb4f5567e70eb"
CASES = [
    ("What condition does resumeNext check before it starts another queued job?", "activeCount < concurrency && queue.size > 0"),
    ("Which expression supplies the pendingCount getter's value?", "queue.size"),
    ("How does clearQueue obtain the abort reason when rejectOnClear is enabled?", "AbortSignal.abort().reason"),
]


def post(url, body, token=None):
    headers = {"Content-Type": "application/json", "User-Agent": "GraphSyncBenchmark/1.0"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = Request(url, data=json.dumps(body).encode(), headers=headers)
    with urlopen(request, timeout=180) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("checkout", "project", "snapshot", "output"):
        parser.add_argument(name)
    parser.add_argument("--model", default="qwen3.5:9b")
    parser.add_argument("--openrouter", action="store_true", help="Use Flint Free for the primary model and keep GraphSync helpers local")
    args = parser.parse_args()
    if args.openrouter:
        args.model = "recursive/flint-v1.0:free"
        if not os.getenv("OPENROUTER_API_KEY"):
            parser.error("Set OPENROUTER_API_KEY for the hosted primary model")
    start = perf_counter()
    lines = subprocess.check_output(["git", "-C", args.checkout, "show", COMMIT + ":index.js"], encoding="utf-8").splitlines()
    read_ms = (perf_counter() - start) * 1000
    full = "\n".join(f"{i}: {line}" for i, line in enumerate(lines, 1))
    base = "http://127.0.0.1:" + os.getenv("GRAPHSYNC_API_PORT", "8000")
    scope = {"snapshot_id": args.snapshot, "ref": "refs/heads/main", "commit_sha": COMMIT}
    results = []
    for question, expected in CASES:
        start = perf_counter()
        search = post(f"{base}/api/v1/projects/{args.project}/knowledge/graph/search",
                      {**scope, "query": question, "limit": 8}, os.environ["GRAPHSYNC_API_TOKEN"])
        ask_ms = (perf_counter() - start) * 1000
        selected = set()
        for hit in search["hits"]:
            node = hit["node"]
            span = (node.get("evidence") or {}).get("span") or {}
            line = span.get("start_line")
            if node["path"] == "index.js" and type(line) is int and 1 <= line <= len(lines):
                selected.update(range(max(1, line - 2), min(len(lines), line + 10) + 1))
        trace = [{"kind": "tool", "caller": "GraphSync benchmark", "step": "Search committed graph",
                  "status": "ok" if selected else "empty", "duration_ms": ask_ms}]
        compact = "\n".join(f"{i}: {lines[i-1]}" for i in sorted(selected))
        row = {"question": question, "ask_ms": ask_ms, "helper_trace": trace, "arms": {}}
        for arm, context in (("full_file", full), ("graphsync", compact)):
            calls = []
            for packet in ([context, full] if arm == "graphsync" else [context]):
                prompt = question + "\nReturn JSON with the exact source expression as quote and its index.js line number as line. If the requested symbol or its implementation is missing, use line 0 to request more source. Return only the JSON object.\n" + packet
                start = perf_counter()
                if args.openrouter:
                    response = post("https://openrouter.ai/api/v1/chat/completions", {
                        "model": args.model, "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0,
                    }, os.environ["OPENROUTER_API_KEY"])
                    usage = response["usage"]
                    calls.append({"prompt_eval_count": usage["prompt_tokens"], "eval_count": usage["completion_tokens"],
                                  "cost": usage.get("cost"), "provider": response.get("provider"),
                                  "finish_reason": response["choices"][0].get("finish_reason"),
                                  "reasoning_tokens": usage.get("completion_tokens_details", {}).get("reasoning_tokens")})
                    content = response["choices"][0]["message"]["content"] or ""
                else:
                    r = post("http://127.0.0.1:11434/api/chat", {"model": args.model, "stream": False, "think": False,
                             "format": "json", "messages": [{"role": "user", "content": prompt}],
                             "options": {"temperature": 0, "num_ctx": 8192}})
                    calls.append({k: r[k] for k in ("prompt_eval_count", "eval_count")})
                    content = r["message"]["content"]
                calls[-1]["caller"] = "GraphSync benchmark"
                calls[-1]["duration_ms"] = (perf_counter() - start) * 1000
                try:
                    answer = json.loads(content)
                except ValueError:
                    answer = {}
                if calls[-1].get("finish_reason") == "length":
                    break
                if not (isinstance(answer, dict) and type(answer.get("line")) is int and answer["line"] == 0):
                    break
            line = answer.get("line") if isinstance(answer, dict) else None
            quote = next((answer[k] for k in ("quote", "source", "expression") if k in answer), None) if isinstance(answer, dict) else None
            passed = type(line) is int and 0 < line <= len(lines) and isinstance(quote, str) and expected in quote and quote in lines[line-1]
            row["arms"][arm] = {"calls": calls, "answer": answer, "pass": passed}
        results.append(row)
        Path(args.output).write_text(json.dumps({"file_read_ms": read_ms, "model": args.model, "commit": COMMIT, "cases": results}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
