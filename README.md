# GraphSync

GraphSync is a branch-aware software factory under development. Its Python backend and Next.js frontend share revision-bound evidence for living architecture and compact agent context.

- [Project context and decisions](docs/CONTEXT.md)
- [Product specification](docs/SPEC.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Frontend design](docs/DESIGN.md)
- [Implementation plan](docs/PLAN.md)
- [Task backlog](docs/TODO.md)
- [Operator demo](docs/DEMO.md)
- [Same-task comparison](docs/COMPARISON.md)
- [QA report](docs/QA_REPORT.md)
- [Unsupported and unverified claims](docs/UNSUPPORTED.md)
- [Agent instructions](AGENTS.md)

## Real pull request benchmark

We tested a real, pinned [p-limit PR #108](https://github.com/sindresorhus/p-limit/pull/108) with **Codex Sol 6.1**. GraphSync executed actual Git diff/history/source reads and test commands on isolated base/head checkouts. These results use real command output, not synthetic CI logs.

| Metric | All LLM | System One first | GraphSync KG + System One |
| --- | ---: | ---: | ---: |
| Sol calls | 3 | 1 | 1 |
| Sol input + output tokens | 99,348 | 28,549 | 24,166 |
| D1 calls | 0 | 11 | 10 |
| Clairic calls | 0 | 2 | 2 |
| Local helper tokens | 0 | 2,216 | 1,812 |
| Elapsed time | 45.87s | 31.65s | 37.22s |
| Sol token reduction vs. All LLM | — | **71.3%** | **75.7%** |
| Review and citation checks | Passed | Passed | Passed |

**How the workflows differ:** All LLM lets Sol choose the reads and checks. System One first lets D1 order a fixed allowlist of actions; GraphSync executes them, Clairic extracts long results, and Sol reviews the evidence once. The KG variant additionally builds revision-bound structural graphs and replaces whole-file context with hash-checked changed-line excerpts and optional graph context selected by D1. This measured flow is implemented in the benchmark scripts; it is not yet the default website chat workflow.

**What was verified:** two independent regression tests fail on the base and pass on the PR head; the head's 22 upstream runtime tests and TypeScript checks pass. Full `npm test` has the same pre-existing TypeScript project-service errors on both revisions, so this is verification of the specific fix, not a fully green release check.

**Limits:** these are separate single runs of one PR, including Codex CLI startup and repeated harness context—not repeated averages or a general accuracy result. Baselines were not rerun for the later variants. D1 selected no optional neighbor nodes in the KG run, so the result does not isolate a benefit from graph relationships. Local helper tokens are separate from Sol tokens, and token reductions are not measured dollar savings. Earlier collector failures and the compact-read retry are documented; they are not included in this completed-run table.

[Methodology and reproduction](docs/REAL_PR_BENCHMARK.md) · [Recorded result summary](docs/benchmarks/pr108-summary.json) · [Codex adapter details](docs/CODEX_BENCHMARK.md). Raw command traces and timelines remain local under `.graphsync/evidence/real-pr-108` and are not included in the repository.

## Development

Install Python 3.12, uv, Node.js, and npm. The exact tested versions are in [dependencies.lock.yaml](dependencies.lock.yaml).

```powershell
uv sync --locked --project backend
npm.cmd ci --prefix frontend
```

From `backend`, run `uv run --locked python -B -m unittest discover -s tests -v` for the offline backend suite.

From the repository root, use PowerShell 7.2 or newer to start the local API and live frontend.

```powershell
.\scripts\dev.ps1
```

Open **Projects** and choose **Import from GitHub**. Enter a public `owner/repository` or `https://github.com/owner/repository` and a project goal. Leave the branch blank to use the repository default. GraphSync clones into its managed storage beside the workspace database and opens the task board. To use a checkout you already have, choose **Register project** and enter its absolute path and a local integration ref such as `refs/heads/main`.

Open **Plans** to draft, approve, and start a run. The task board shows the resulting tasks for the selected Git snapshot.

Open **Knowledge graph**, select a branch snapshot, and click **Index revision**. GraphSync parses Python, JavaScript, TypeScript, and React JSX/TSX. The **Repository map** shows connected nodes grouped by directory. Select a node for evidence, or use **Impact analysis** to follow incoming or outgoing relationships up to three steps. The explorer labels coverage limits and heuristic or unresolved references.

Open **Feature map** from the sidebar or the Knowledge graph. Choose a branch and select **Generate feature map** to run the local Ollama extraction model (Clairic Flash by default). Select an inferred feature to see the implementing symbol, its source lines, and the model that proposed it. Refresh to continue a partial extraction. The Knowledge map and Feature map share the saved results for that revision.

From **Source evidence**, show the exact excerpt and draft a bounded replacement. **Preview edit** displays the diff and checks the candidate file's grammar. **Start shadow graph** analyzes unsaved changes in an isolated session. After reviewing a valid preview, approve it and click **Commit to new branch** to create a local `factory/edits/` branch. Refresh branches to index the new revision.

**Search by concept** uses local symbol and path ranking with common code vocabulary. For optional Google AI Studio reranking, install the `gemini` extra, set `GRAPHSYNC_ENABLE_GEMINI_EMBEDDINGS=1` and `GRAPHSYNC_GEMINI_EMBEDDING_API_KEY` in the backend environment, then explicitly select Google AI Studio in the search form. The hosted request uses small redacted query and symbol metadata inputs. [Gemini Developer API embeddings](https://ai.google.dev/gemini-api/docs/embeddings)

Open **Project skills** to review committed `SKILL.md` files under `.agents/skills`, `.claude/skills`, `.codex/skills`, `.opencode/skills`, or `skills`. Each enabled selection is pinned to the reviewed content hash on that branch. A changed file needs a new review. Enabled skills are eligible for advisory ranking under the existing tool policy.

## Embarko deployment

Run `pwsh -File deploy/embarko/package.ps1 -OutputPath graphsync.tar.gz` to package the committed revision. Upload the archive to one Embarko app and set `GRAPHSYNC_PUBLIC_ORIGIN` to its HTTPS app origin. Embarko supplies `PORT` and `DATA_DIR`. The app exposes Next.js, starts the Python API on loopback with a process-generated token, and stores projects under `DATA_DIR`. The repository manifest uses `lock: false` so a later deploy cannot re-lock the app.

The Embarko app's Private/Public setting is the access control. **Private** requires a sign-in with an authorized workspace account. **Public** gives anyone with the app URL full workspace access, including repository imports, plan approvals and runs, task changes, and source commits; do not publish a Public app backed by sensitive projects. The workspace proxy only requires requests to arrive at the configured app host, because Embarko does not supply member identity headers on a Public app.

To enable hosted skill ranking, set `GRAPHSYNC_ENABLE_CLOUDFLARE_DECISIONS=1`, `GRAPHSYNC_CLOUDFLARE_ACCOUNT_ID`, and `GRAPHSYNC_CLOUDFLARE_API_TOKEN` in the backend environment. Select **Ask Cloudflare Workers AI** when ranking. The default model is Clef Flash. Set `GRAPHSYNC_CLOUDFLARE_DECISION_MODEL=jev` to use pinned Jev 1.14 through Cloudflare. The project page reports the model or local fallback used for the decision. [Clef Flash](https://developers.cloudflare.com/workers-ai/models/clef-flash/) · [Jev 1.14](https://developers.cloudflare.com/ai/models/typesafe/jev-1.14.0/)

Set `GRAPHSYNC_API_TOKEN` before launching if you also want to use the authenticated API directly. The launcher otherwise creates a temporary token shared only by the two local server processes. [Local workspace](http://127.0.0.1:3000) · [API docs](http://127.0.0.1:8000/docs)

Use `.\scripts\dev.ps1 -Fixtures` for a labeled sample board. Install Chromium once with `npx playwright install chromium`. Run `npm.cmd test` from `frontend` for fixture checks. Set `GRAPHSYNC_TEST_LIVE` to `1`, `events`, `plans`, `graph`, `github`, `skills`, `studio`, `chat`, `capabilities`, or `living` to test the corresponding flow with the local API and disposable data. Set `GRAPHSYNC_CAPTURE_GRAPH=1` in `graph` mode to also capture GraphSync’s committed `main`. Run `npm.cmd run build` for a production build.

Run `uv run --locked python -B -m app.integrations` from `backend` to check the local parser and RTK dependencies. The [integration guide](backend/app/integrations/README.md) describes the optional Gemini smoke test.

The optional local MCP adapter runs over stdio. From `backend`, run `uv sync --locked --extra mcp` and start `uv run --locked --extra mcp python -B -m app.integrations.graph_mcp`. Set `GRAPHSYNC_MCP_PROJECT`, `GRAPHSYNC_MCP_SNAPSHOT`, `GRAPHSYNC_MCP_REF`, `GRAPHSYNC_MCP_COMMIT`, and the local `GRAPHSYNC_API_TOKEN` for the exact indexed snapshot before launching. The adapter connects to the loopback API on `GRAPHSYNC_API_PORT`, default `8000`, and exposes `ask_knowledge` as a revision-bound knowledge tool.

The local-only Ollama provider uses `d1-omni:latest` for decisions and `hf.co/Xylolabs/clairic-flash-GGUF:Q4_K_M` for extraction and synthesis. Install Clairic Flash with `ollama pull hf.co/Xylolabs/clairic-flash-GGUF:Q4_K_M`. Override the installed tags with `GRAPHSYNC_OLLAMA_DECISION_MODEL` and `GRAPHSYNC_OLLAMA_EXTRACTION_MODEL`. Set `GRAPHSYNC_SKILL_ROOTS` to the absolute local folders that may be registered as skill sources; separate multiple roots with the platform path separator. Hosted providers remain opt-in and are not required for the local release. Browser captures for the history, map, answer, model and skill-source flows are in `.graphsync/evidence/studio`.

Open **Settings** in a project to configure an optional OpenAI-compatible large model for **Project chat**. The key is sent once over the local authenticated proxy, stored in a permission-restricted file beside the SQLite database, and never returned to the browser, logged or committed. The UI only shows a four-character hint and health. The chat model may call the allowlisted GraphSync read tools (`lookup_symbol`, `symbol_references`, `trace_relationships`, `read_source`, `ask_knowledge`) in process under the selected snapshot; it cannot run shell commands, arbitrary HTTP, SQL writes or other MCP servers. Loopback base URLs work by default; remote HTTPS origins require `GRAPHSYNC_HOSTED_ALLOW_NONLOOPBACK=1`. Local Ollama models still handle decisions and knowledge extraction when no hosted model is configured. Browser captures for settings and chat are in `.graphsync/evidence/chat`.

The workspace now includes **Living architecture** (System/Feature/Code evidence, revision history and clearly labeled branch comparison), **Read-only SQL** (allowlisted project-scoped views with mutation denied), and **Capabilities** (catalog vs granted vs exposed vs used, denial reasons, and clarification inbox). The execution runtime exposes dispatch, checks, repair and merge-gating APIs for workers; no provider process starts until a dispatch is made with an allowlisted adapter. Browser captures are in `.graphsync/evidence/living` and `.graphsync/evidence/capabilities`.

Regenerate the frontend API types from `backend` after changing a shared wire contract.

```powershell
uv run --locked python -B -m app.main | ..\frontend\node_modules\.bin\openapi-typescript.cmd --output ..\frontend\lib\api.generated.ts
```
