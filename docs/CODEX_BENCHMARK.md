# Codex evidence benchmark

Run from this checkout with `PYTHONPATH=backend` using the backend virtual environment:

```powershell
$env:PYTHONPATH = 'backend'
backend\.venv\Scripts\python.exe scripts/benchmark_codex.py .graphsync/evidence/codex-sol61-run
backend\.venv\Scripts\python.exe scripts/render_triage_benchmark.py .graphsync/evidence/codex-sol61-run
```

Requires an existing Codex CLI login and access to `gpt-6.1-sol`. No OpenAI API key is copied or required by this adapter. Each decision runs `codex exec` with low reasoning effort, read-only sandbox, user configuration excluded, shell/apps/hooks/delegation disabled, and web search disabled. Unexpected native tool events invalidate the comparison. GraphSync executes only the synthetic fixture's declared read actions. Batched independent reads are supported in every arm.

The three arms share the fixture, model, grading, ten-decision ceiling, and 180-second per-decision timeout. All LLM receives raw artifacts; compact uses deterministic excerpts; System One uses D1 and Clairic. Local models must be loaded and probed before the assisted run. No context or KV settings are changed by this adapter.

This is a structured-decision protocol through the Codex CLI, not native dynamic tool calling. Each request starts a fresh CLI session with the full benchmark conversation. Reported input/output and cached-input counts come from `turn.completed`; they include Codex's own prompt and repeated session overhead. They cannot be compared directly with raw HTTP model counts as though the harnesses were identical. CLI startup time is included. Authentication uses the existing Codex session; subscription usage is not an API dollar invoice.

Reports retain final decisions, non-reasoning events, fixture and harness hashes, exact evidence, helper processing counts, timing and grades. No private reasoning items are retained. The HTML timeline separates local helper counts and marks subscription dollar cost unavailable. This is a small synthetic diagnostic benchmark, not a real-repository accuracy or sandbox certification. A single ordered run does not establish general latency or token savings.

`codex-sol61-v1` used a preliminary single-action protocol and must not be used to claim fair efficiency gains. `codex-sol61-batched-v2` enables batching and is the corrected comparison.
