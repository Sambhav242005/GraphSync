# DEMO.md — GraphSync operator walkthrough

Evidence basis: commands, routes, environment names and response contracts below were cross-checked against the repository source at **`0fff769`** (the "Complete knowledge views, capabilities and execution runtime" commit on `codex/full-factory-build`, the base SHA assigned to this task). That revision contains the wave 1 and wave 2 views. The local `main` checkout used to author this file is at `92ba1e1` and does **not** yet contain chat, settings, capabilities, living architecture, read-only SQL or the execution runtime; those views are documented here as branch-local yet-to-be-integrated work, not as current on `main`. See [UNSUPPORTED.md](UNSUPPORTED.md) for the integration gap.

No live hosted provider call, real Codex worker process or measured hackathon result is claimed. Counts quoted from handoffs are attributed, not re-measured here.

## 1. Install and start

Verified pins live in `dependencies.lock.yaml` (Python 3.12.16, uv 0.13.10, Node 26.12.1, npm 11.20.0, Git 2.56.0.windows.4) and in `backend/uv.lock` / `frontend/package-lock.json`. Licences and versions are in `THIRD_PARTY_NOTICES.md`.

From the repository root in PowerShell 7.2+:

```powershell
uv sync --locked --project backend
npm.cmd ci --prefix frontend
.\scripts\dev.ps1                      # live API on 127.0.0.1:8000, Next.js on 127.0.0.1:3000
.\scripts\dev.ps1 -Fixtures             # labeled fixture board, development mode only
.\scripts\dev.ps1 -WebPort 3001 -ApiPort 8001   # alternate ports (dev.ps1 parameters)
```

`scripts/dev.ps1` generates a temporary `GRAPHSYNC_API_TOKEN` when none is set, shares it with the two local processes only, polls `/api/v1/health` for `status=ok, api_version=v1`, and restores the previous process environment and stops the API on exit.

## 2. Environment variables used by this walkthrough

| Variable | Where read | Purpose / default |
|---|---|---|
| `GRAPHSYNC_API_TOKEN` | `backend/app/api/projects.py`, `frontend/app/api/workspace/[...path]/route.ts`, `graph_mcp.py` | Local operator bearer token; launcher creates a temporary one if unset |
| `GRAPHSYNC_API_PORT` | `scripts/dev.ps1`, `frontend/lib/server-workspace.ts`, MCP binding | API port, default `8000` |
| `GRAPHSYNC_DB_PATH` | `backend/app/main.py` | SQLite path, default `<repo>/.graphsync/factory.sqlite3` |
| `GRAPHSYNC_FIXTURES` | `frontend/lib/fixtures.ts` | `1` enables labeled fixtures in development only |
| `GRAPHSYNC_PUBLIC_ORIGIN` | `frontend/lib/server-workspace.ts`, `skill_sources.py` | Hosted app origin; disables local folder skill sources |
| `GRAPHSYNC_HOSTED`, `PORT`, `DATA_DIR` | `backend/main.py`, `ollama.py` | Embarko runtime; `GRAPHSYNC_HOSTED=1` disables local Ollama |
| `GRAPHSYNC_OLLAMA_DECISION_MODEL` / `GRAPHSYNC_OLLAMA_EXTRACTION_MODEL` | `ollama.py` | Override tags `d1-omni:latest` / `hf.co/Xylolabs/clairic-flash-GGUF:Q4_K_M` |
| `GRAPHSYNC_SKILL_ROOTS` | `skill_sources.py` | Absolute local folder roots, path-separator separated |
| `GRAPHSYNC_HOSTED_ALLOW_NONLOOPBACK` | `openai_compatible.py` | Set to `1` to permit a remote HTTPS settings base URL; loopback HTTP works by default |
| `GEMINI_API_KEY`, `GRAPHSYNC_GEMINI_MODEL` | `integrations/gemini.py`, `.env.example` | Optional hosted Gemini reasoning |
| `GRAPHSYNC_ENABLE_GEMINI_EMBEDDINGS`, `GRAPHSYNC_GEMINI_EMBEDDING_API_KEY` | `knowledge/search.py` | Opt-in Google AI Studio reranking |
| `GRAPHSYNC_ENABLE_CLOUDFLARE_DECISIONS`, `GRAPHSYNC_CLOUDFLARE_ACCOUNT_ID`, `GRAPHSYNC_CLOUDFLARE_API_TOKEN`, `GRAPHSYNC_CLOUDFLARE_DECISION_MODEL` | `integrations/cloudflare.py` | Opt-in hosted skill ranking; `jev` selects pinned Jev 1.14 |
| `GRAPHSYNC_MCP_PROJECT`, `_SNAPSHOT`, `_REF`, `_COMMIT` | `graph_mcp.py` | Bind the stdio MCP adapter to one committed snapshot |
| `GRAPHSYNC_TEST_LIVE`, `GRAPHSYNC_TEST_TOKEN`, `GRAPHSYNC_TEST_PYTHON`, `GRAPHSYNC_CAPTURE_GRAPH` | `frontend/playwright.config.ts`, specs | Test mode selection and disposable data |

## 3. Views and what to do in them

All browser routes are under `http://127.0.0.1:3000`. The browser calls the same-origin proxy `/api/workspace/...`; direct API calls use `/api/v1/...` with the bearer token. The sidebar labels below are taken from `frontend/app/workspace.tsx` at `0fff769`.

| View / URL | Operator action | Backend contract (verified route) |
|---|---|---|
| Projects `/projects` | Choose **Import from GitHub** (`owner/repository` or HTTPS URL, optional branch) or **Register project** (absolute local path + integration ref such as `refs/heads/main`) | `GET/POST /api/v1/projects`, `POST /api/v1/projects/clone` |
| Task board `/projects/{id}/board` | Select a branch snapshot; filter by status and run; open a card for requirement, dependencies, branch/base/head and evidence | `GET /api/v1/projects/{p}/branches`, `/tasks`, `/events`; `POST /api/v1/projects/{p}/tasks/{t}/actions` |
| Plans `/projects/{id}/plans` | Draft, edit, approve, start a run; board shows the resulting tasks | `GET/POST /api/v1/projects/{p}/plans`, `PATCH /plans/{plan_id}`, `POST /plans/{plan_id}/approve`, `POST /runs` |
| Knowledge graph `/projects/{id}/graph` | Select snapshot, **Index revision**; Repository map, impact analysis up to three steps; source excerpt, preview edit, shadow graph, approved **Commit to new branch** (`factory/edits/`); concept search | `POST /api/v1/projects/{p}/knowledge/graph/index`, `GET .../graph`, `GET .../graph/source`, `POST .../graph/search`, `.../graph/overlays`, `.../graph/edits/preview`, `.../graph/edits/commit` |
| Changes `/projects/{id}/changes` | Follow commit and working-tree history to an evidence-bound diff | `GET /api/v1/projects/{p}/changes`, `/changes/detail` |
| Knowledge map `/projects/{id}/map` | **Build semantic map**, inspect System/Feature/Code rows and evidence, **Mark reviewed**, open review history | `GET /api/v1/projects/{p}/knowledge/map`, `POST .../map/refresh`, `POST .../map/review`, `GET .../map/history` |
| Ask Knowledge `/projects/{id}/ask` | Ask a revision-bound question; inspect answer, run trace and evidence; **Compare runs** reports direct vs routed pipeline | `POST /api/v1/projects/{p}/knowledge/graph/ask`, `POST .../knowledge/graph/compare` |
| Living architecture `/projects/{id}/living` | Read System/Feature/Code evidence, history and explicit branch comparison; proposal-only rows are labeled, never merged truth | `GET /api/v1/projects/{p}/living/architecture`, `/living/history`, `POST .../living/compare`, `POST .../living/retrieve` |
| Read-only SQL `/projects/{id}/sql` | List allowlisted views, choose one (`facts`, `units`, `reviews`, `branches`, `snapshots`, `architecture`), bind structured filters; raw statements are denied | `GET /api/v1/projects/{p}/sql/views`, `POST /api/v1/projects/{p}/sql/query` |
| Local models `/projects/{id}/models` | **Check availability**; cards report role, tag, health, parameters, digest and last probe | `GET /api/v1/models/local` (probes Ollama `127.0.0.1:11434` `/api/tags` and `/api/show`) |
| Project skills `/projects/{id}/skills` | Review committed `SKILL.md` files; enable a reviewed selection pinned by content hash; add/refresh/remove external sources | `GET /api/v1/projects/{p}/skills`, `/skills/detail`, `POST .../skills/selection`, `.../skills/rank`, `.../skills/sources`, `/sources/refresh`, `/sources/remove` |
| Project chat `/projects/{id}/chat` | Ask the optional hosted large model; inspect allowlisted tool calls and stopped reason | `POST /api/v1/chat` |
| Settings `/projects/{id}/settings` | Configure, test and remove the optional OpenAI-compatible model (see §4) | `GET/POST/DELETE /api/v1/settings/models`, `POST /api/v1/settings/models/test` |
| Capabilities `/projects/{id}/capabilities` | Inspect catalog vs granted vs exposed vs used, denial reasons and the clarification inbox | `GET /api/v1/projects/{p}/capabilities/catalog`, `/audit`, `/clarifications`; `POST .../capabilities/manifest`, `/triage`, `/clarifications/{c}/answer` |
| Execution APIs (no dedicated page at `0fff769`) | Dispatch, checks, preview, merge candidate decision and repair; no provider process starts without a dispatch using an allowlisted adapter | `GET /api/v1/execution/{p}/status`, `/checks`; `POST /api/v1/execution/{p}/dispatch`, `/reconcile`, `/tasks/{t}/checks/run`, `/tasks/{t}/preview`, `/tasks/{t}/merge/prepare`, `/candidates/{c}/decide`, `/tasks/{t}/repair` |

## 4. OpenAI-compatible key setup (Settings → Project chat)

Do this only if an operator intentionally configures a hosted large model. The core workspace works without it.

1. Open `/projects/{id}/settings`. The page reports **Not configured** and **No key stored** until saved.
2. Enter an `http(s)` **origin only** base URL (no path), a model id, and the API key, then choose **Save settings**. The key is posted once through the same-origin proxy in the JSON body `{provider:"openai-compatible", base_url, model, api_key}`.
3. The server stores the key in `<GRAPHSYNC_DB_PATH>.key` (written `0600` on POSIX, permission-checked on read); the metadata row stores only `key_hint` (last four characters). The browser never receives the key again.
4. Choose **Test connection** to call `POST /api/v1/settings/models/test`; health shows reachability and latency. **Remove settings** clears the key and metadata.
5. Open `/projects/{id}/chat`. The model may call only `lookup_symbol`, `symbol_references`, `trace_relationships`, `read_source` and `ask_knowledge`, executed in process under the selected snapshot. Denied calls are visible; there is no shell, arbitrary HTTP or SQL write path.

A remote HTTPS base URL is rejected unless `GRAPHSYNC_HOSTED_ALLOW_NONLOOPBACK=1` is set in the **backend** environment. This is a server-side opt-in, not a browser setting. No live hosted request was made while verifying this documentation.

## 5. Skill sources and the MCP adapter

Skill source roots (from `backend/app/capabilities/skill_sources.py`):

```powershell
$env:GRAPHSYNC_SKILL_ROOTS = "C:\path\to\allowed\skills;D:\another\root"
```

Folders must be absolute and inside a configured root; symlinks/reparse points, protected directory names and remote hosted origins are denied. Committed `SKILL.md` files under `.agents/skills`, `.claude/skills`, `.codex/skills`, `.opencode/skills` or `skills` are discovered per branch and pinned by content hash when enabled.

stdio MCP adapter (from `backend`, requires the optional extra):

```powershell
uv sync --locked --extra mcp
$env:GRAPHSYNC_API_TOKEN = "<local token>"
$env:GRAPHSYNC_MCP_PROJECT = "<project UUID>"
$env:GRAPHSYNC_MCP_SNAPSHOT = "<snapshot UUID>"
$env:GRAPHSYNC_MCP_REF = "refs/heads/main"
$env:GRAPHSYNC_MCP_COMMIT = "<indexed commit SHA>"
$env:GRAPHSYNC_API_PORT = "8000"
uv run --locked --extra mcp python -B -m app.integrations.graph_mcp
```

Tools exposed: `lookup_symbol`, `symbol_references`, `trace_relationships`, `ask_knowledge`, `read_source`, `read_shadow_graph`, `preview_edit`, plus the `graphsync://scope/graph-facts` resource and three prompts. Every return is checked against the bound project/snapshot before release.

## 6. Direct API checks

```powershell
$h = @{ Authorization = "Bearer $env:GRAPHSYNC_API_TOKEN" }
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/health"
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/projects" -Headers $h
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/models/local" -Headers $h
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/settings/models" -Headers $h
```

Interactive API documentation is served at `http://127.0.0.1:8000/docs`. The browser proxy rejects cross-site requests with `workspace_host_denied` and foreign origins with `workspace_origin_denied`.

## 7. Verification commands

From `backend`:

```powershell
uv run --locked python -B -m unittest discover -s tests -v
uv run --locked python -B -m unittest discover -s tests -p test_hosted_chat.py -v   # pattern from CONTRACT_HOSTED
uv run --locked python -B -m app.integrations                                       # local AST/TS parser and RTK probe
uv run --locked --extra gemini python -B -m app.integrations --live                  # opt-in, needs a private key
uv run --locked python -B -m app.main | ..\frontend\node_modules\.bin\openapi-typescript.cmd --output ..\frontend\lib\api.generated.ts
```

From `frontend`:

```powershell
npx playwright install chromium
npm.cmd test
$env:GRAPHSYNC_TEST_LIVE = "studio";     npm.cmd test   # changes/map/ask/models
$env:GRAPHSYNC_TEST_LIVE = "chat";       npm.cmd test   # intercepted settings/chat, no live key
$env:GRAPHSYNC_TEST_LIVE = "capabilities"; npm.cmd test # intercepted catalog/grant/clarification harness
$env:GRAPHSYNC_TEST_LIVE = "living";     npm.cmd test   # intercepted System/Feature/Code + SQL harness
$env:GRAPHSYNC_TEST_LIVE = "graph"; $env:GRAPHSYNC_CAPTURE_GRAPH = "1"; npm.cmd test
npm.cmd run build
```

Supported `GRAPHSYNC_TEST_LIVE` values at `0fff769`: `1`, `events`, `plans`, `graph`, `github`, `skills`, `studio`, `chat`, `capabilities`, `living`. Routine runs are offline with disposable databases.

Hosted packaging (manual deployment only):

```powershell
pwsh -File deploy/embarko/package.ps1 -OutputPath graphsync.tar.gz
```

## 8. Screenshots and evidence paths

Browser captures are local, **gitignored** artifacts written by Playwright under `.graphsync/evidence/`; they are not committed to this branch and are not present in the delivery-docs worktree. Directory names are confirmed by the specs and by existing artifacts in the lead/full-factory worktrees:

| Path | Contents (observed file names) | Status |
|---|---|---|
| `.graphsync/evidence/studio` | `changes-light.png`, `ask-answer.png`, `map-reviewed.png`, `map-dark.png`, `map-focus.png`, `map-mobile.png`, `models-dark.png`, `skills-source.png` | Present in the local-knowledge lead worktree; produced by `studio` live spec |
| `.graphsync/evidence/skills` | `skills-light.png`, `skills-dark.png`, `skills-focus.png`, `skills-narrow.png`, `skills-error.png` | Present in the local-knowledge lead worktree |
| `.graphsync/evidence/graph`, `t02`, `t15`, `t15-plans`, `t16` | board/graph/plan/event captures, light/dark, focus, mobile, denial, stale | Present in the local-knowledge lead worktree |
| `.graphsync/evidence/chat` | `settings-unconfigured.png`, `settings-configured.png`, `settings-healthy.png`, `settings-error.png`, `settings-dark.png`, `settings-narrow.png`, `chat-unconfigured.png`, `chat-answer.png`, `chat-denied.png`, `chat-error.png`, `chat-focus.png`, `chat-narrow.png` | Present in `full-factory-build` / `chat-ui` worktrees; intercepted browser flow |
| `.graphsync/evidence/capabilities` | `capabilities-light.png`, `capabilities-dark.png`, `capabilities-focus.png`, `capabilities-narrow.png`, `capabilities-empty.png`, `capabilities-error.png`, `capabilities-answered.png` | Present in `full-factory-build` / `capabilities-decisions` worktrees; intercepted browser harness |
| `.graphsync/evidence/living` | `living-light.png`, `living-dark.png`, `living-mobile.png`, `sql-denied.png`, `context-ack.png` | Present in `full-factory-build` / `knowledge-completion` worktrees; intercepted browser harness |

The TODO handoff at `0fff769` records 170 backend tests plus TypeScript, a production build and the intercepted chat Playwright flow for wave 1, and 187 backend tests plus TypeScript, a production build and all Playwright modes for wave 2. Those are reported results, not re-run measurements; the wave 2 UI modes are browser-harness/intercepted tests.
