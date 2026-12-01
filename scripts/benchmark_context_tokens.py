"""Compare full-file and GraphSync context on three pinned p-limit source questions.

Run with Python, a registered and indexed p-limit project, and GRAPHSYNC_API_TOKEN.
Pass the checkout, GraphSync project UUID, snapshot UUID, and output JSON path.
"""
import argparse
import json
import os
import subprocess
from pathlib import Path
from urllib.request import Request, urlopen

COMMIT = "a8a6fbec4e0e866d6d779b10889bb4f5567e70eb"
CASES = [
    ("What condition does resumeNext check before it starts another queued job?", "activeCount < concurrency && queue.size > 0"),
    ("Which expression supplies the pendingCount getter's value?", "queue.size"),
    ("How does clearQueue obtain the abort reason when rejectOnClear is enabled?", "AbortSignal.abort().reason"),
]


def post(url, body, token=None):
    headers = {"Content-Type": "application/json"}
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
    args = parser.parse_args()
    lines = subprocess.check_output(["git", "-C", args.checkout, "show", COMMIT + ":index.js"], encoding="utf-8").splitlines()
    full = "\n".join(f"{i}: {line}" for i, line in enumerate(lines, 1))
    base = "http://127.0.0.1:" + os.getenv("GRAPHSYNC_API_PORT", "8000")
    scope = {"snapshot_id": args.snapshot, "ref": "refs/heads/main", "commit_sha": COMMIT}
    results = []
    for question, expected in CASES:
        ask = post(f"{base}/api/v1/projects/{args.project}/knowledge/graph/ask",
                   {**scope, "question": question, "focus_path": "index.js"}, os.environ["GRAPHSYNC_API_TOKEN"])
        compact = "\n".join(f"{e['path']} starting at line {e['line']}:\n{e['text']}" for e in ask["evidence"])
        row = {"question": question, "helper_trace": ask["trace"], "arms": {}}
        for arm, context in (("full_file", full), ("graphsync", compact)):
            calls = []
            for packet in ([context, full] if arm == "graphsync" else [context]):
                prompt = question + "\nReturn JSON with the exact source expression as quote and its index.js line number as line. If more source is needed, use line 0.\n" + packet
                r = post("http://127.0.0.1:11434/api/chat", {"model": args.model, "stream": False, "think": False,
                         "format": "json", "messages": [{"role": "user", "content": prompt}],
                         "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 150}})
                calls.append({k: r[k] for k in ("prompt_eval_count", "eval_count")})
                try:
                    answer = json.loads(r["message"]["content"])
                except ValueError:
                    answer = {}
                if isinstance(answer, dict) and answer.get("line"):
                    break
            line = answer.get("line") if isinstance(answer, dict) else None
            quote = next((answer[k] for k in ("quote", "source", "expression") if k in answer), None) if isinstance(answer, dict) else None
            passed = type(line) is int and 0 < line <= len(lines) and isinstance(quote, str) and expected in quote and quote in lines[line-1]
            row["arms"][arm] = {"calls": calls, "answer": answer, "pass": passed}
        results.append(row)
        Path(args.output).write_text(json.dumps({"model": args.model, "commit": COMMIT, "cases": results}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
