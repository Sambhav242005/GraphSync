# GraphSync

GraphSync is a branch-aware software factory under development. Its Python backend and Next.js frontend share revision-bound evidence for living architecture and compact agent context.

- [Project context and decisions](docs/CONTEXT.md)
- [Product specification](docs/SPEC.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Frontend design](docs/DESIGN.md)
- [Implementation plan](docs/PLAN.md)
- [Task backlog](docs/TODO.md)
- [Agent instructions](AGENTS.md)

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

From **Source evidence**, show the exact excerpt and draft a bounded replacement. **Preview edit** displays the diff and checks the candidate file's grammar. **Start shadow graph** analyzes unsaved changes in an isolated session. After reviewing a valid preview, approve it and click **Commit to new branch** to create a local `factory/edits/` branch. Refresh branches to index the new revision.

**Search by concept** uses local symbol and path ranking with common code vocabulary. For optional Google AI Studio reranking, install the `gemini` extra, set `GRAPHSYNC_ENABLE_GEMINI_EMBEDDINGS=1` and `GRAPHSYNC_GEMINI_EMBEDDING_API_KEY` in the backend environment, then explicitly select Google AI Studio in the search form. The hosted request uses small redacted query and symbol metadata inputs. [Gemini Developer API embeddings](https://ai.google.dev/gemini-api/docs/embeddings)

Open **Project skills** to review committed `SKILL.md` files under `.agents/skills`, `.claude/skills`, `.codex/skills`, `.opencode/skills`, or `skills`. Each enabled selection is pinned to the reviewed content hash on that branch. A changed file needs a new review. Enabled skills are eligible for advisory ranking under the existing tool policy.

## Choose a coding harness on the board

Open a **live** task card and choose **Harness** in the task details. The card displays the saved choice. Existing tasks use **Ollama** directly. **Codex** and **OpenCode** start the selected CLI in an isolated Linux container on the next local review or dispatch. Selection is per task and persists across reloads. The selection does not start a job, change the owner or authorize a merge. A reserved attempt locks the choice until it ends.

All three options use your local Ollama model. The CLI adapters run one proposal turn with no repository mount, host credentials, external network or tool grants. They do not use your hosted Codex subscription or OpenCode account. GraphSync validates the replacement and runs tests independently. Unavailable harnesses fail explicitly. There is no automatic switch to another provider.

For the CLI options, install npm, a local Linux x86-64 Docker engine, and Ollama with `ministral-3:3b`. From `backend`, install the pinned harness image once. Installation needs access to the npm and Docker registries. Run this again when the pinned versions change.

```powershell
uv run --locked python -m app.agents.install_harnesses
uv run --locked python -m app.agents list
```

Start or restart the local API to apply migration 010. Choose a harness and use the review or dispatch commands below. Use `app.agents history PROJECT_UUID` to see the harness and model used for each dispatched attempt. For a feature branch, start a fresh approved run with an existing local branch as the task target. The run pins that branch independently. Its output requires separate integration review. Feature runs started before migration 010 lack that pin.

The optional `GRAPHSYNC_HARNESS_SMOKE=1` test runs both real CLIs and their sibling checks against disposable Git data with `uv run --locked python -B -m unittest tests.test_local_review.LocalReview.test_live_harness_selection -v`.

## Review a local coding proposal

Start a plan in the local board. Choose a ready task on the integration branch with **both** the source and its sibling test listed as exact planned paths. Use a standalone Python module with a standard-library `test_*.py` unittest, or a JavaScript module with a `*.test.js`, `*.test.cjs` or `*.test.mjs` Node test. The test should import the module and assert the required behavior. Commit both files before starting the run.

Use a trusted local Ollama service on loopback port 11434 with `ministral-3:3b` installed and a local Linux Docker engine with the official `node:22-bookworm` image already present. The checker uses the image's Node or system Python 3.11. It installs no dependencies and has no network access. From `backend`, list ready tasks and substitute the printed IDs and your actual paths and symbol in the example.

```powershell
uv run --locked python -m app.agents list
uv run --locked python -m app.agents review PROJECT_UUID TASK_UUID src/math.js add src/math.test.cjs
```

Set `GRAPHSYNC_DB_PATH` to the local API database if using a custom location. The command sends only the task title, acceptance criteria and selected definition to local inference. Review the escaped diff and check output. Enter skips publication. Typing the displayed hash prefix in an interactive terminal creates a local `factory/edits/` branch. Refresh the board's branches to inspect it. The original checkout is untouched.

The check runs only the two named files, with no package configuration or other project files. Treat the test code and its output as untrusted. A passing check still requires project-wide review and verification. This command records proposal evidence without changing task status, merging or pushing. A moved branch requires a fresh run. To exercise the disposable Git smoke tests with real local inference and Docker, set `GRAPHSYNC_LOCAL_REVIEW_SMOKE=1` and run `uv run --locked python -B -m unittest tests.test_local_review -v`.

## Dispatch, verify and integrate local tasks

Start the local API from this revision first so it applies the SQLite migrations. Use a private workspace and a trusted local Docker engine. These commands run on the operator's machine. Hosted visitors cannot launch the dispatcher through the web API.

For the complete workflow, register a repository with an existing **dedicated** integration ref under `refs/heads/factory/integration/` that is not checked out. For example, create a separate local ref in the project with `git branch factory/integration/product HEAD` before registration. GraphSync cannot publish to `main` or a human checkout. The simpler review workflow above also works with a regular integration branch.

After approving and starting a plan on the board, use `app.agents list` to find a ready task. Run the commands below from `backend`, replacing the example IDs and paths. Each step prints the identifier for the next step.

```powershell
uv run --locked python -m app.agents dispatch PROJECT_UUID --job TASK_UUID math.js add math.test.cjs --repair
uv run --locked python -m app.agents history PROJECT_UUID
uv run --locked python -m app.agents apply PROJECT_UUID ATTEMPT_UUID
uv run --locked python -m app.agents verify PROJECT_UUID ATTEMPT_UUID
uv run --locked python -m app.agents candidate PROJECT_UUID ATTEMPT_UUID
uv run --locked python -m app.agents publish PROJECT_UUID CANDIDATE_UUID --owned-ref refs/heads/factory/integration/product
```

- **Dispatch** reserves an attempt on the board. Repeat `--job` once for a second independent task. Each task gets one model request and an isolated check. The optional `--repair` permits one further attempt after test exit code 1 if the approved budget allows. The model receives the previous candidate without raw test logs. Missing providers and timeouts never trigger unrestricted execution.
- **Apply** shows the saved diff and requires its hash prefix. Enter leaves the attempt paused. Use `reject PROJECT_UUID ATTEMPT_UUID` to mark it failed and release the task for a budgeted retry. After a dispatcher crash, `recover PROJECT_UUID ATTEMPT_UUID` restores a saved review or marks an interrupted attempt failed. Recovery refuses a live process lock. It cannot stop an in-flight model request.
- **Verify** runs the supported suite at the approved branch commit. A failure returns the task to Build. A pass advances it to Optimize with integration pending. For parallel tasks, finish both branch reviews before publishing either one. A changed integration head invalidates a pending review and requires a fresh plan run.
- **Candidate** creates a Git merge object and runs the suite again on its exact tree. Review the local target and candidate diff. **Publish** requires a second interactive confirmation. Git checks the expected target before updating it. If the target moved, prepare a new candidate. If publication was interrupted, repeat the publish command with the same candidate ID to reconcile the ref. Only observed integration advances the task to Done. There is no remote push or deployment.

The suite runner supports flat, dependency-free projects in a single language with up to 128 regular files and 1 MiB of committed input. It runs root-level `test_*.py` files with unittest or `*.test.js`, `*.test.cjs`, and `*.test.mjs` files with Node. It excludes README.md, LICENSE and .gitignore. Nested packages, package manifests, symlinks, mixed-language trees, external dependencies and custom build commands are unsupported. Keep test conventions consistent. A passing suite establishes only what the repository tests exercise. Logged evidence includes the revision, image, suite digest and exit code. Raw terminal output is not stored in the workspace database.

## Embarko deployment

Run `pwsh -File deploy/embarko/package.ps1 -OutputPath graphsync.tar.gz` to package the committed revision. Upload the archive to one Embarko app and set `GRAPHSYNC_PUBLIC_ORIGIN` to its HTTPS app origin. Embarko supplies `PORT` and `DATA_DIR`. The locked app exposes Next.js, starts the Python API on loopback with a process-generated token, and stores projects under `DATA_DIR`.

The Embarko app's Private/Public setting is the access control. **Private** requires a sign-in with an authorized workspace account. **Public** gives anyone with the app URL full workspace access, including repository imports, plan approvals and runs, task changes, and source commits; do not publish a Public app backed by sensitive projects. The workspace proxy only requires requests to arrive at the configured app host, because Embarko does not supply member identity headers on a Public app.

To enable hosted skill ranking, set `GRAPHSYNC_ENABLE_CLOUDFLARE_DECISIONS=1`, `GRAPHSYNC_CLOUDFLARE_ACCOUNT_ID`, and `GRAPHSYNC_CLOUDFLARE_API_TOKEN` in the backend environment. Select **Ask Cloudflare Workers AI** when ranking. The default model is Clef Flash. Set `GRAPHSYNC_CLOUDFLARE_DECISION_MODEL=jev` to use pinned Jev 1.14 through Cloudflare. The project page reports the model or local fallback used for the decision. [Clef Flash](https://developers.cloudflare.com/workers-ai/models/clef-flash/) · [Jev 1.14](https://developers.cloudflare.com/ai/models/typesafe/jev-1.14.0/)

Set `GRAPHSYNC_API_TOKEN` before launching if you also want to use the authenticated API directly. The launcher otherwise creates a temporary token shared only by the two local server processes. [Local workspace](http://127.0.0.1:3000) · [API docs](http://127.0.0.1:8000/docs)

Use `.\scripts\dev.ps1 -Fixtures` for a labeled sample board. Install Chromium once with `npx playwright install chromium`. Run `npm.cmd test` from `frontend` for fixture checks. Set `GRAPHSYNC_TEST_LIVE` to `1`, `events`, `plans`, `graph`, `github`, or `skills` to test the corresponding flow with the local API and disposable data. Set `GRAPHSYNC_CAPTURE_GRAPH=1` in `graph` mode to also capture GraphSync’s committed `main`. Run `npm.cmd run build` for a production build.

Run `uv run --locked python -B -m app.integrations` from `backend` to check the local parser and RTK dependencies. The [integration guide](backend/app/integrations/README.md) describes the optional Gemini smoke test.

The optional local MCP adapter runs over stdio. From `backend`, run `uv sync --locked --extra mcp` and start `uv run --locked --extra mcp python -B -m app.integrations.graph_mcp`. Set `GRAPHSYNC_MCP_PROJECT`, `GRAPHSYNC_MCP_SNAPSHOT`, `GRAPHSYNC_MCP_REF`, `GRAPHSYNC_MCP_COMMIT`, and the local `GRAPHSYNC_API_TOKEN` for the exact indexed snapshot before launching. The adapter connects to the loopback API on `GRAPHSYNC_API_PORT`, default `8000`.

Regenerate the frontend API types from `backend` after changing a shared wire contract.

```powershell
uv run --locked python -B -m app.main | ..\frontend\node_modules\.bin\openapi-typescript.cmd --output ..\frontend\lib\api.generated.ts
```
