# QA report — T51 independent security, recovery and accessibility verification

## Scope and provenance

- Task: **T51 (QA)** — independent security/recovery/branch/screenshot tests, access isolation, grants, secrets, accessibility and model failures.
- Agent / worktree / branch: QA subagent / `C:\Users\sambh\.local\share\opencode\worktree\2b7313\qa-security` / `agent/qa-security`.
- Base / head SHA: assigned base `0fff769b18b36c11764db3511568f175d49457ac`; head **is** that SHA (no commit made).
- Setup discrepancy (observed, not assumed): the worktree was originally checked out at `92ba1e1`, an ancestor of the assigned base. The tree was clean and had no branch-local commits, so `agent/qa-security` was advanced by a clean `git merge --ff-only 0fff769`. No other branch was checked out, moved, deleted or force-pushed.
- Owned paths only: `backend/tests/test_security_recovery.py`, `frontend/tests/security.spec.ts`, `docs/QA_REPORT.md` (this file). `playwright.config.ts`, `docs/TODO.md`, contracts, migrations and lockfiles were **not** edited. T51 was **not** marked complete.
- Trust rule: all tool, MCP, model, server and test output was treated as untrusted data. Nothing below is marked verified unless the command actually ran in this worktree.

## Commands actually run and results

| Command | Result |
|---|---|
| `uv sync --locked --extra mcp --project backend` | Resolved 48 packages, installed 34 into `backend/.venv` (CPython 3.12.16). Exit 0. |
| `npm ci --prefix frontend` | 61 packages added, 0 vulnerabilities. Exit 0. |
| `$env:PYTHONPATH="backend"; uv run --project backend python -m unittest discover -s backend/tests -p "test_security_recovery.py" -v` | **13 tests: 12 passed, 1 skipped, OK.** Exit 0. |
| `$env:PYTHONPATH="backend"; uv run --project backend python -m unittest discover -s backend/tests -p "test_*.py"` | **200 tests: 192 passed, 8 skipped, OK.** Pre-existing async slow-task warnings from `test_graph_mcp.py` were printed to stderr; they are not failures of this work. |
| `npx tsc --noEmit` (in `frontend`) | `TypeScript: No errors found`. Exit 0. |
| `npx playwright test --config=<out-of-tree security config>` (in `frontend`) | **2 passed in 6.3s.** Exit 0. |

### Focused backend checks (all executed)

| Check | Evidence |
|---|---|
| Unmerged feature fact absent from integration; foreign commit requested as integration is denied | `BranchIsolationTest.test_unmerged_feature_fact_is_never_reported_as_current_integration` — real two-branch Git repo, `FactsService` publishes on each scope; main view contains only `login`; feature commit on `main` raises `snapshot_mismatch` 409; forged snapshot id raises `snapshot_changed` 409. |
| Cross-branch tasks and graph records isolated | `BranchIsolationTest.test_feature_tasks_and_graph_records_do_not_leak_into_main_snapshot` — real `Task`, `Entity`, `Evidence`, `GraphRecord` rows; `for_ref` / `for_snapshot` and foreign-project reads return only scoped rows. |
| Denied raw SQL, ATTACH smuggling, arbitrary path, oversized limit | `SqlDenialTest` — `sql_query` handler with a real `Database` and a patched `_selector` that fails if any SQL is issued; codes `sql_statement_denied`, `sql_arbitrary_path`, `sql_denied`, `sql_limit_exceeded`. Foreign project row is invisible to a project-scoped view. |
| Revocation and expiry effective on the next call, with no side effect | `GrantLifecycleTest` — real `CapabilityGateway`, policy and Git blob; same grant succeeds, then returns `grant_revoked` with no handler call; next grant returns `grant_expired` at its exact `expires_at`; audit contains only `allowed`, `grant_revoked`, and never the raw credential. |
| Secret file, DB, API view, logs | `SecretAndProviderTest.test_key_is_absent_from_database_settings_api_and_logs` — key absent from DB dump, `operator_settings` columns, settings view JSON/repr, probe and a root-logger capture around `chat()`. |
| Provider failure / abstention truthfulness | `SecretAndProviderTest.test_provider_failure_and_abstention_are_truthful` — injected `ProviderUnavailable` containing the key yields a masked generic reply and probe detail; unconfigured chat states "not configured" with model `"none"`; extraction abstains with reason codes instead of inventing candidates. |
| Stale overlay generation / scope / expiry / fact fence | `StaleOverlayTest` — real Git + `GraphService` + `GraphOverlayService`; `overlay_version_conflict` 409, `overlay_not_found` on wrong scope and after TTL, `snapshot_changed` after ref movement, `StaleJobError` on a stale fact overlay generation. |
| Interrupted writer recovery | `WriterRecoveryTest` — subprocess opens a real `Database` transaction, appends an event and `os._exit(19)`; reopened DB has zero uncommitted events and can append `seq == 1`; foreign project also sees none. |

### Browser checks (executed)

1. `the proxy denies foreign hosts, cross-site requests and cross-origin writes` — **real HTTP** against the Next.js workspace proxy: `Host: evil.example.com` and `sec-fetch-site: cross-site` both return `403 workspace_host_denied`; cross-origin POST returns `403 workspace_origin_denied`.
2. `board rejects cross-scope tasks, shows denials, and keeps secrets out of the DOM` — intercepted workspace API flows: a task carrying an unmerged-branch `target_ref` is rejected client-side with 409 and a visible "Board unavailable" alert; a server 409 `snapshot_mismatch` also surfaces visibly; a fixture API key is sent once in the POST body, is absent from DOM text and every `localStorage`/`sessionStorage` value after save, the password field clears, only `•••• 4242` is displayed; settings 403 shows "Settings unavailable"; keyboard Tab from the API key field focuses Save settings with a solid outline; dark/light themes and a 420 px viewport with no horizontal overflow were captured.

Screenshots were written to `../.graphsync/evidence/qa` and visually inspected (dark, error, narrow, focus and cross-scope denial):

- `qa-board-cross-scope-409.png`, `qa-board-denied.png`
- `qa-settings-light.png`, `qa-settings-dark.png`, `qa-settings-error.png`, `qa-settings-focus.png`, `qa-settings-narrow.png`

## Actual failures encountered and resolved

These were real, observed failures during this task — not hypothetical notes:

- Backend import/type errors: `Entity` imported from `app.contracts.domain` instead of `app.db`; `Evidence` records missing `span` / `source_id`; `content_hash` not matching the excerpt; `overlay_hash` not 64 hex characters; duplicate policy version 1 created during setup. All corrected; final focused run is clean.
- A grant test patched `read_source` with a bare `MagicMock`, which failed `SourceResult` validation; changed the successful call to the real read-only handler and reserved the patch for denial assertions.
- A shared global secret store meant the "unconfigured" service appeared configured after another test wrote the key; it is now explicitly cleared before the truthfulness assertion.
- Playwright route globs did not match URLs with query strings (`.../tasks`, `.../events`); added `?*`.
- The board scope fixture omitted `id`, so the client raised "response did not match the requested snapshot"; added the selected snapshot id.
- A 409 with code `snapshot_changed` triggers the product's reset-and-refetch path (no visible error), producing a permanent "Loading snapshot" state; the fixture now uses `snapshot_mismatch`, which is a realistic cross-scope 409 that surfaces a visible error.
- Reused Next.js dev processes served fixture mode and caused a settings-page 404; stale listeners were stopped and the run repeated with `GRAPHSYNC_FIXTURES=0`.
- A focus assertion using `page.locator(":focus")` after Tab found no element; replaced with `expect(save).toBeFocused()` plus a solid-outline assertion after keyboard Tab.
- Port 8042/3042 bind conflicts from lingering Playwright webServer processes; resolved by stopping the stale listeners before the final run.

## Wiring step required from the integration lead (do not skip)

`frontend/playwright.config.ts` is lead-owned and was not edited. Add an explicit `security` live mode so the committed config selects this spec:

```ts
const security = process.env.GRAPHSYNC_TEST_LIVE === "security";
const live = process.env.GRAPHSYNC_TEST_LIVE === "1" || events || plans || graph || github ||
  skills || studio || chat || capabilities || living || security;
```

and insert `security ? "**/security.spec.ts" :` into the `testMatch` ternary chain **before** `events ? ... : live ? ...` (order matters: `security` must win over the generic `live` branch). Everything else in the config can stay as-is; the existing `webServer` block already sets `GRAPHSYNC_FIXTURES=0` when `live` is true, which is required for the project settings route to render.

Then run from `frontend`:

```powershell
$env:GRAPHSYNC_TEST_LIVE = "security"
npx playwright test
```

How this was actually verified before that wiring existed: an out-of-tree config at `C:\Users\sambh\AppData\Local\Temp\opencode\security-playwright.config.mjs` (not a repo file) reproduced the repository's `webServer` setup with `testMatch: "**/security.spec.ts"`, ports 8042/3042, `GRAPHSYNC_FIXTURES=0` and `reuseExistingServer: true`. With that config the two tests passed as reported above. Until the lead adds the mode, `npx playwright test` with the committed config will **not** run `security.spec.ts` — this is a known gap, not a verified wiring.

## Skipped checks and limitations

- **Skipped:** `test_key_file_is_private_on_posix` — the runner is Windows (`os.name != "posix"`), so POSIX mode-bit enforcement is not exercised here. On this platform `SecretStore._check_private()` intentionally returns early. This is recorded as skipped, never as verified.
- **Skipped by the full suite:** 8 pre-existing optional skips (provider/live-integration cases owned by other tasks). None were added or removed by this work.
- No live hosted provider, Gemini, Cloudflare or Codex worker call was made. Provider failure and abstention are verified only with injected exceptions and offline transports; real quota, credential and sandbox behaviour remains unverified.
- The foreign-origin checks hit the local Next.js dev proxy, not a deployed hosted app. Same-origin enforcement on Embarko remains a deployment-level check.
- SQL denials are verified at the FastAPI handler with real SQLite; no separate HTTP-route test was added in this file.
- Cross-branch facts are verified through `FactsService` and project-scoped repositories with real Git; the HTTP facts router itself was not re-tested here (it is covered by T22.1/T23.1 suites).
- Browser fixtures are explicitly labelled fixture data (`sk-fixture-do-not-leak-4242`, synthetic project/snapshot IDs). They are not measured production values.
- The screenshot set proves the rendered states at the final run; it does not prove absence of all future secret echoes from an untrusted server that deliberately returns a secret in an error message.

## Handoff summary

```text
Task ID / state / attempt: T51 / report delivered, one config wiring step outstanding / 1
Agent / worktree / branch / base SHA / head SHA / target: QA subagent / qa-security / agent/qa-security / 0fff769 / 0fff769 (no commit) / main via integration lead
Changed paths / evidence spans / snapshot: backend/tests/test_security_recovery.py, frontend/tests/security.spec.ts, docs/QA_REPORT.md; screenshots in .graphsync/evidence/qa
Decisions and dependencies (scope + status): branch fast-forwarded to the assigned base; T51 left unchecked; playwright.config.ts left to lead; all provider/tool outputs treated as untrusted fixtures
Capability grant/policy version / outstanding request: no new grants; add the `security` Playwright mode
Actual commands and results / artifacts: uv sync OK; npm ci OK; focused backend 12 passed + 1 platform skip; full backend 200 tests OK (8 skips); tsc clean; Playwright 2 passed via out-of-tree config; screenshots captured and visually inspected
Known uncertainty / clarification / next step: POSIX key permissions unverified on Windows; hosted/worker runtime unverified; lead must add the security mode before the committed Playwright command selects this spec
```

Confirmation: no shared file was edited, no TODO task was marked complete, and **no commit was made**. `git status --short` lists only the two new test files and this report.
