# COMPARISON.md — T40 / T40 evidence and honest boundaries

Agent: E2E · branch `agent/comparison-e2e` · base SHA supplied `0fff769` · worktree HEAD `92ba1e1` at start of work.
Owned paths only: `scripts/compare_factory.py`, `backend/tests/test_end_to_end.py`,
`frontend/tests/e2e.spec.ts`, `docs/COMPARISON.md`. No shared contract, config, lockfile or TODO was edited.
No commit was made. No TODO task was marked complete.

`docs/CONTRACT_WAVE2.md` was not present in the agent's original worktree because that worktree was
created before the contract commit. The contract exists on the lead branch and was integrated with
this harness; no contract change was made by this work.

## 1. Reproducible same-task harness (T40)

`scripts/compare_factory.py` runs one bounded, local fixture issue twice from the **same generated
base commit**: once with conventional direct file/Git/Python tooling and once through GraphSync's
real offline services (project registration → approved plan → run → attempt/worktree dispatch →
minimal capability grant → worker edit + real checks → structural graph → merge candidate and gates →
integration state). Both runs use the same brief, acceptance checks, 30 s per-check timeout and
`max_attempts=1`. The worker is an injected `OfflineWorker` callable; no Codex process, network call,
Gemini request, Cloudflare request or hosted model is used.

Command actually run:

```text
uv sync --locked --extra mcp --project backend
uv run --project backend python scripts/compare_factory.py
```

The harness writes `.graphsync/evidence/comparison/report.json` and `report.md` at the repository
root (ignored by Git). Re-running overwrites those artifacts with new measurements and a new random
fixture base SHA; the JSON records the exact base commit used.

### Measured in the run recorded at `.graphsync/evidence/comparison/report.json`

| Item | Conventional direct tools | GraphSync factory flow |
|---|---:|---:|
| elapsed, measured wall clock | 160.467 ms | 2266.521 ms |
| `unittest` exit / passed | 0 / true | 0 / true |
| `git diff --check` exit / passed | 0 / true | 0 / true |
| check timeouts | none | none |
| failures | none | none |
| diffs identical | true | true |
| acceptance results identical | true | true |
| provider requests | 0 | 0 |
| provider-reported tokens | unreported (no call) | unreported (no call) |
| fixture input/output tokens, **assigned not measured** | 128 / 32 | 128 / 32 |

Measured local processing stages (ms, conventional / GraphSync): setup 5.164 / 165.297,
dispatch n/a / 492.808, capability grant n/a / 127.801, worker edit 0.328 / 352.678,
checks 123.984 / 132.061, verification n/a / 171.324, graph index n/a / 303.017,
merge gate n/a / 610.318, diff 30.882 / 43.173.

These are **one local fixture case**, measured on this machine, not a benchmark, not a claim about
model quality, and not a comparison of hosted inference. Timings are recorded, not inferred. The
elapsed delta in that report is 2106.054 ms. The fixture token numbers are assigned bookkeeping from
the offline adapter and are never presented as provider-reported usage.

## 2. Backend integration walkthrough (T50 portion)

`backend/tests/test_end_to_end.py` uses temporary real Git repositories, the authenticated ASGI API,
an injected attempt/worker and `FakeProvider` from `test_history_ask.py`. No real Codex process and
no hosted model run.

Command and observed result:

```text
uv run python -B -m unittest discover -s tests -p test_end_to_end.py -v
Ran 1 test in 3.666s — OK
```

The single test exercises, in order: project registration (API) → branch inventory → plan creation
and approval (API) → approved run with two independent tasks → injected dispatch and approved-branch
worktree provisioning → minimal `read-source` grant and denied `shell` capability → injected worker
edit and commit (human checkout untouched) → clarification note and task block while the unrelated
task stays ready → observed recovery, check evidence with two real command results → structural
graph nodes/facts and an offline-provider Ask at the exact commit → immutable merge candidate preview,
wrong-approval and premature-publish denials, exact approval and publication → integration states
through `merged`. The test asserts real events (`note.created`, `verification.completed`,
`merge.candidate.changed`, `merge.published`) and leaves the unrelated task `ready/pending`.

The clarification portion is **simulated**: a real structured `log` intake record with dedup and a
real scheduler block/recovery are used, but T38's inbox, cooldown, options and approved-answer
unblock service are not implemented in this branch. The human answer is recorded as a `decision`
intake record with status `proposed`; it is not treated as an authorization to unblock.

## 3. Browser walkthrough (T50 portion)

`frontend/tests/e2e.spec.ts` creates a real temporary Git checkout, registers it through the browser
using the authenticated same-origin Next.js proxy, seeds an approved run through that same proxy,
then walks board, branch and status filters, Changes, Knowledge graph, Knowledge map, Ask Knowledge,
Local models and Project skills. It verifies 401 unauthenticated upstream, 403 cross-origin proxy
write, 409 wrong-snapshot graph read, and a visible "Graph unavailable" state after a deliberate
test-only interception that rewrites a local graph read's snapshot ID. No external service is
intercepted. No question is submitted and no semantic map build or model call is made.

Run with a temporary config outside the repository, because `playwright.config.ts` has no `e2e` mode:

```text
GRAPHSYNC_TEST_API_PORT=8052 GRAPHSYNC_TEST_ORIGIN=http://127.0.0.1:3052 \
  npx playwright test --config=<temp config> --reporter=list --timeout=120000
1 passed (14.1s); test body 10.2s
```

Isolated ports 8052/3052 were used because 8042/3042 were occupied by another worktree's servers;
the spec reads `GRAPHSYNC_TEST_API_PORT` / `GRAPHSYNC_TEST_ORIGIN` so it does not depend on fixed
ports. Screenshots are in `.graphsync/evidence/e2e` (ignored by Git): board light/dark/focus/mobile,
changes, architecture light and denied, architecture map, chat settings, local models and
capabilities. Light and dark board captures, the denial state and the capabilities page were
visually inspected; no overflow was detected at 390 px on the board.

### Exact wiring the lead must add to `frontend/playwright.config.ts`

Do not edit it here. Add an `e2e` mode beside the existing mode flags:

```ts
const e2e = process.env.GRAPHSYNC_TEST_LIVE === "e2e";
const live = process.env.GRAPHSYNC_TEST_LIVE === "1" ||
  events || plans || graph || github || skills || studio || e2e;
```

and add `e2e ? "**/e2e.spec.ts" :` as the first branch of `testMatch`. Then
`GRAPHSYNC_TEST_LIVE=e2e npm test --prefix frontend` collects only this spec with fixtures off.
If the default ports are busy, change the config's `apiPort` / `origin` and webServer URLs to match
`GRAPHSYNC_TEST_API_PORT` / `GRAPHSYNC_TEST_ORIGIN`; the spec defaults to 8042/3042.

## 4. Verification commands and outputs

| Command | Observed output |
|---|---|
| `uv sync --locked --extra mcp --project backend` | 48 packages resolved, 34 installed, exit 0 |
| focused `test_end_to_end.py` unittest | `Ran 1 test in 3.666s — OK`, exit 0 |
| `npm ci --prefix frontend` | 61 packages added, 0 vulnerabilities, exit 0 |
| `npx tsc --noEmit` | `TypeScript: No errors found`, exit 0 |
| temporary-config Playwright run | 1 passed (14.1s), exit 0 |
| harness | wrote both reports, `diffs_identical=True acceptance_identical=True`, exit 0 |

## 5. What was simulated

- The coding worker in both workflows: a deterministic Python callable writes the exact fixture
  patch. No agent session, no Codex process, no reasoning trace.
- Provider tokens: zero requests and zero provider-reported tokens. The 128/32 input/output values
  are assigned by the fixture adapter only to keep the two flows' bookkeeping comparable.
- Clarification: real note intake and scheduler block/recovery, but no T38 inbox, dedup policy,
  options, cooldown or approved decision service.
- Ask Knowledge and semantic map in the browser: the pages were opened and inspected; no question
  was submitted and no map was built, so no Ollama or hosted inference was invoked.
- The browser graph denial: a deliberate test-only rewrite of a **local** API request's snapshot ID.
  It does not simulate an external service failure.
- The hosted comparison: no Gemini request, no Cloudflare ranking call, no live quota or token
  measurement. SPEC F18's "same Gemini model" comparison is therefore **not** demonstrated.

## 6. What remains unverified

- T13 real Codex adapter/sandbox, usage reporting, cancellation and capability/turn probes.
- T14 real concurrent dispatch of two workers on distinct branches.
- F18 with a real hosted Gemini key, real model responses, provider-reported tokens and budgets.
- T19 branch/worktree diff UI, candidate queue and conflict view; T24 read-only SQL;
  T25 manifests/subscriptions/deltas; T26 System projection and branch comparison;
  T27 human Q&A SQL tab; T30/T31 verification studio and real artifacts tied to a preview;
  T32 automated test/repair/optimization loop; T33 workforce/usage timeline.
- T34/T37/T38/T39 full capability catalog, grant inspector, clarification inbox and approval flow.
- T51 independent security/recovery/accessibility review and T52 final delivery evidence.
- Graphical inspection of every screenshot state (only the listed captures were reviewed).

No pass value above is fabricated: each number comes from the cited command output or the saved
JSON/Markdown report. The single case study is not a statistical result.
