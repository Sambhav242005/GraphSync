# Codex benchmarks

## Pygments repair comparison

The task added quoted, delimited lists to the shared Pygments option parser and two filters. GraphSync and standalone Codex started from the same 2,798-file checkout and used `gpt-6.1-sol` at low reasoning effort. GraphSync ran through the board service with local D1 routing. Standalone used the native CLI and resumed its original thread for repairs.

### Token accounting

Each row sums the provider requests in one turn. The last column equals input minus cached input plus output. Output includes reasoning tokens.

| Run and turn | Input | Cached input | Output | Excluding cache |
| --- | ---: | ---: | ---: | ---: |
| GraphSync implementation | 5,907 | 0 | 1,759 | 7,666 |
| GraphSync first repair | 7,838 | 5,904 | 337 | 2,271 |
| GraphSync second repair | 8,418 | 7,835 | 213 | 796 |
| **GraphSync total** | **22,163** | **13,739** | **2,309** | **10,733** |
| Standalone implementation | 80,836 | 72,878 | 1,933 | 9,891 |
| Standalone repair | 58,239 | 56,970 | 629 | 1,898 |
| **Standalone total** | **139,075** | **129,848** | **2,562** | **11,789** |

GraphSync used 1,056 fewer tokens overall (8.96%). D1 used another 1,135 local tokens, counted separately. The first provider requests had different cache hits, zero for GraphSync and 10,496 for standalone. Token differences do not establish dollar or subscription savings.

### Why the repair totals differ

Both implementations initially failed checks for the NUL separator and the longest matching tag. GraphSync needed a second repair when four cross-checks exposed incorrect highlighting of empty names. Its two repairs used 3,067 tokens against 1,898 for standalone.

GraphSync sent no source excerpts on either repair. Each request reused all but three tokens of the preceding input. The earlier answer can still enter the next request as uncached input. Standalone processed some edits through tool calls during implementation. See [how to interpret the counters](CODEX.md#routing-and-cache-accounting).

Both candidates built successfully and passed the same 140 targeted checks, including each other's tests and 34 previous regression cases. GraphSync passed 85 primary checks and 55 cross-checks. Standalone passed 83 and 57. The full upstream suite was outside this comparison.

### Measurement scope

- GraphSync implementation commit `e3a9adb131079b0e25ee8f3d049313d8dae1e5cf`.
- Pygments upstream commit `156d85fdd18d34427fe893527e71da91dcfb0eb5` with the benchmark setup applied at local revision `d29ce12e78c325b26807090562490f43a4285541`.
- Two additional GraphSync experiments used 10,285 and 11,049 tokens excluding cached input. The first fell back during local model startup. The second tested an output target that increased usage and was removed. The four runs together used 43,856 Sol tokens, excluding supervision.
- The local evidence archive `Pygments-repair-comparison-evidence.zip` has SHA-256 `e78559b69c8c12f6df0bd08ba83dd9abf126d5a2a6ae1c038611d4dda4da776f`. Its offline audit checks provider counts, prompt hashes, worker receipts and verification logs. The archive stays outside Git.

## Synthetic decision benchmark

The commands below run a separate fixture for evaluating routing decisions. They do not reproduce the Pygments task.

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
