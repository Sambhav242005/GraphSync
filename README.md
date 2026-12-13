# GraphSync

GraphSync is a branch-aware software factory under development. Its Python backend and Next.js frontend share revision-bound evidence for living architecture and compact agent context.

- [Project context and decisions](docs/CONTEXT.md)
- [Product specification](docs/SPEC.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Frontend design](docs/DESIGN.md)
- [Implementation plan](docs/PLAN.md)
- [Task backlog](docs/TODO.md)
- [Agent instructions](AGENTS.md)

## Windows ZIP

Extract the complete Windows x64 package and double-click **Start GraphSync.cmd**. See [the Windows guide](docs/WINDOWS.md) for setup, local data and updates. The packaged web build needs no npm or Python installation. Git, the local Docker engine and Codex account are external tools.

## Open an installed Windows workspace

Double-click **Start GraphSync.cmd**. It builds the production frontend and opens [Projects](http://127.0.0.1:3052/projects) when both services respond. Allow a minute for startup. Run it again to reopen the board. **Stop GraphSync.cmd** closes the local services. Stop active tasks in the board first. Closing the browser tab leaves the services running.

The launcher uses the existing backend virtual environment, frontend installation, local database, Node.js, and loopback ports 3052 and 8052. A new checkout needs the dependency installation below. Repository execution also needs Git, Docker and your signed-in Codex client. The launcher checks for the Windows Store Codex app when the native client is missing from PATH.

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

For local board merges, select **Create a dedicated local integration branch** when registering or importing. GraphSync creates a new `factory/integration/` branch at that commit. Your original checkout stays on its current branch. Existing projects using an ordinary branch can still create review branches.

Open **Plans** to draft, approve, and start a run. The task board shows the resulting tasks for the selected Git snapshot.

Open **Knowledge graph**, select a branch snapshot, and click **Index revision**. GraphSync parses Python, JavaScript, TypeScript, and React JSX/TSX. The **Repository map** shows connected nodes grouped by directory. Select a node for evidence, or use **Impact analysis** to follow incoming or outgoing relationships up to three steps. The explorer labels coverage limits and heuristic or unresolved references.

From **Source evidence**, show the exact excerpt and draft a bounded replacement. **Preview edit** displays the diff and checks the candidate file's grammar. **Start shadow graph** analyzes unsaved changes in an isolated session. After reviewing a valid preview, approve it and click **Commit to new branch** to create a local `factory/edits/` branch. Refresh branches to index the new revision.

**Search by concept** uses local symbol and path ranking with common code vocabulary. For optional Google AI Studio reranking, install the `gemini` extra, set `GRAPHSYNC_ENABLE_GEMINI_EMBEDDINGS=1` and `GRAPHSYNC_GEMINI_EMBEDDING_API_KEY` in the backend environment, then explicitly select Google AI Studio in the search form. The hosted request uses small redacted query and symbol metadata inputs. [Gemini Developer API embeddings](https://ai.google.dev/gemini-api/docs/embeddings)

Open **Project skills** to review committed `SKILL.md` files under `.agents/skills`, `.claude/skills`, `.codex/skills`, `.opencode/skills`, or `skills`. Each enabled selection is pinned to the reviewed content hash on that branch. A changed file needs a new review. Enabled skills are eligible for advisory ranking under the existing tool policy.

## Run Codex from the local Kanban board

1. Open the project board and select the branch. Use **Chat with Codex** to ask a question or create a task. For example, ask “Create a task to fix rounding in the invoice total and add a regression test.” Check the proposed title and acceptance criteria and choose **Create and run** to start immediately or **Approve and create task** to queue it for later. You can also use **Plans** and leave planned paths empty.
2. New tasks default to your signed-in Codex account, including tasks created via the API without a harness. To start an existing task, open a ready coding task. Select **Codex** and click **Run Codex on repository**. The task runs in the background on its pinned commit. You can leave the card and come back. Only use this with repositories you are authorized to share with the provider.
3. Select **Review checked changes**. Inspect every changed file, the tests and the skills included in the request. **Reject proposal** leaves Git unchanged. **Commit to new branch** creates a local review branch, then GraphSync checks the committed revision. If branch verification was interrupted, use **Retry branch verification**.
4. For a dedicated integration branch choose **Review local merge**. Check the destination, revision and diff, then choose **Approve local merge**. GraphSync verifies the candidate, updates only the dedicated local target and refreshes the board. A target advanced through approved GraphSync merges gets a fresh candidate and a new approval. Changes made outside that history require a new task on the new revision. No remote is updated.

On restart the local server checks for interrupted runs. A saved proposal returns to review. A running repository attempt with a saved checkpoint can reconnect to the same Codex thread. A recorded verification is restored only when its task, attempt, snapshot, turn and proposed changes match. A failed check supplies its saved diagnostic for the next repair. A check interrupted before its result was saved may run again in a fresh container. If there is no checkpoint or checked proposal, the attempt fails and can be retried within its budget. GraphSync checks previously approved publications against Git without replaying the merge. **Recover interrupted run** is a manual fallback.

When a dependency merges, start the newly ready task on the updated dedicated branch. GraphSync accepts a changed input only through a chain of approved local merges and records the exact revision used by the new attempt. Existing attempts keep their original inputs.

Codex uses the existing ChatGPT login of the desktop user running GraphSync. Use a native Codex client on PATH with App Server stdio and dynamic tool support (tested with 0.177.4). Sign in once. Start Docker with Linux containers and BuildKit enabled. GraphSync prepares the project runner automatically. Standalone tests without a package manifest use the same pinned Node 22 image as the project runner. GraphSync downloads it from the public registry when missing, before receiving any repository files. No Ollama service is involved in Codex runs. Hosted deployments cannot access the local worker. Provider quotas and retention apply.

### Schedule parallel Codex work

Choose **Codex workers → View queue** on the board. The branch and Run filters set the initial scope. Select **Include all project branches** to review tasks on other branches. Confirm **Schedule tasks** for the displayed Codex tasks. No terminal, file selection or test selection is required. New tasks require a separate approval.

The local service has two repository worker slots shared by scheduled and manually started tasks. Single-use approvals expire after 24 hours. Each batch supports up to 50 tasks. The queue survives a restart and waits for dependencies to merge. Two independent tasks can run together on separate branches or on the same managed integration commit. On a shared commit, finish or dismiss both proposals before merging. Review the changes one at a time. After the first merge, open the second task and choose **Review local merge** to check the combined revision. An old approval cannot publish it. Conflicts stay blocked for a repair. Keep the local services and Docker running. **Clear queue** withdraws pending approvals in the displayed scope. Stop an active worker from its card.

The scheduler never commits, merges or pushes automatically. Pause, cancel, reassignment, changing the harness or changing dependencies removes a pending approval. Clear and reschedule a blocked item after correcting the issue. An ordinary retry needs a new approval. A checked repair option authorizes one follow-up attempt.

### Repair a failed branch or local merge

**Queue one Codex repair** is checked by default on branch approval and merge review. It authorizes one fresh attempt on the same task if a reviewed branch fails its checks, combined checks fail, or the approved changes conflict. Clear the checkbox to inspect the failure before choosing **Repair with Codex**. The original branch and evidence are retained. A repair uses the latest approved target, a fresh scoped permission and the task's remaining attempt budget. It cannot commit or merge without a new review. Use **Clear queue** to withdraw an unstarted repair. Dependent tasks wait for the repaired change to merge.

### Worker permissions

Open **Permissions** in a project to see the latest 100 Codex repository grants at the selected branch and commit. **Check local tools** checks the native client, ChatGPT sign-in and local Docker engine without sending a prompt. The grant details separate selected capabilities, granted access, what was sent with an accepted turn and observed use. Skill exposure cannot prove that Codex followed the instructions.

The project policy applies to every branch. Disable repository runs and code questions, exclude reviewed skills, restrict extra file requests to 0–24 or set a 5–40 minute deadline. The initial context includes eligible excerpts even with zero extra reads. Resolve active work and pending reviews before saving. A policy change clears pending scheduling approvals. It cannot grant a worker direct shell, network, MCP or publishing access. **Revoke access** prevents the next call or recovery of an active grant. A step in progress may finish. Revocation cannot recall previously shared data.

### Board chat and project skills

Chat sends up to 12 recent messages, branch card metadata, selected acceptance criteria, selected run status or check summaries and eligible project skills. Select a running or reviewed card to ask about progress, commands or repairs. The browser tab keeps the 12 most recent accepted messages for each project revision in session storage. Reloading restores text only. Pending actions and failed prompts are excluded. **New chat** clears the current revision's history. Codex can propose creation, pause, resume, retry, cancel, switching to Codex and starting repository work. Confirm each proposal in chat. The scheduler checks the task version and state again.

Select **Ask about code** in chat for read-only questions. Mention a function or file to find closer matches. GraphSync searches the committed branch snapshot and sends up to four eligible excerpts to Codex. Expand each citation for the path, line numbers and actual source. This mode excludes working directory edits, chat history, skill instructions and task actions. Only the latest answer stays in the open board. Check the cited code before relying on a model interpretation.

In **Project skills**, enable a committed `SKILL.md` on the selected branch. System 1 ranks enabled skills for each request. GraphSync loads up to three relevant skills within 16 KiB. A question about enabled skills can include up to six. Oversized, sensitive and stale instructions are skipped. Look for **Loaded skills** after a reply or in the review. This confirms inclusion in context. A model can still ignore an instruction. These settings are separate from personal skills installed outside the project.

### Inspect evidence and steer a running task

**Architecture** indexes the selected Git commit. Browse a directory, choose a file, and open an exact symbol under **Code**. Use **Compare with** to inspect differences in source, definitions, inputs and revision-specific decisions. **Revision history** opens saved explanations in read-only mode. **Export Markdown** downloads a snapshot with its source references and commit. An incomplete index is labeled. Static explanations cannot establish which code ran.

**Decisions** lets you record, revise or retract a requirement. The default is the selected branch at its current commit. Choose **Share across all branches** only for rules that should follow the entire project. Conflicting versions on the same topic are flagged. Affected Codex workers receive changed decisions at the next turn. Outdated proposals cannot be approved or integrated.

**Evidence & SQL** answers questions about requirements, checks and static behavior locally. Source questions use signed-in Codex. A question cannot modify the board. Expand **Available tables** for the four read-only projections, or use the example query. Results are capped at 100 rows and 64 KiB.

### System 1 routing

Open **System 1** below a chat reply or in **Review checked changes** to see the route, model, selection method and elapsed time. The review keeps decisions for the initial implementation and each repair. Token totals appear only when Codex reports them.

The local board uses your existing Codex account for an additional low-effort classification request per chat message, repository attempt and repair. This consumes account quota and adds latency. The router picks a separate available model ending in `-mini` or `-luna` with low effort support. The default coding model handles answers and implementation. The router receives a bounded request, relevant skill names and descriptions, and task labels or eligible paths. Repair routing includes a short filtered diagnostic. Skill instructions and repository file bodies go only to the coding session.

The router can prioritize files, suggest a strategy and narrow the tools offered to Codex. It cannot switch your harness, approve an action or change test results. If the router fails, abstains or has no compatible model, GraphSync identifies the local fallback. Set `GRAPHSYNC_SYSTEM1=local` on the backend to use local rules for every decision. Cloudflare ranking in Project skills remains a separate opt-in action.

### Repository execution limits

Choose **Stop Codex run** to cancel a running repository task, or ask chat to cancel it and confirm the proposal. GraphSync closes the Codex session and discards pending edits. An active Docker step can finish first. The card stays running until the worker exits. Cancellation is terminal for that task. The local API uses one process for live controls.

If **Codex needs clarification** appears, open the paused task. Answer the question and choose **Answer and continue**. The worker releases its slot while waiting and can ask once per attempt. Your reply stays with the attempt, goes to the existing Codex thread and grants no permissions. Answer within the original run window. Dismissal or timeout ends the attempt so you can retry. Independent branches keep running.

Each repository attempt opens a persistent Codex thread. The Codex client stores its history locally, which can include eligible source and diagnostics. GraphSync stores a recovery checkpoint in the workspace database until the attempt stops or enters review. Protect both storage locations. It retains context through file reads, edits and repairs until the attempt ends. Retrying opens a new thread. GraphSync keeps the review, session counts and verification evidence locally. The review shows the implementation model and last turn’s reported thread token total separately from routing usage. After a disconnect or server restart, GraphSync can reconnect twice within the original run window (40 minutes by default). It checks the account, task, policy, model, branch, skills, thread and latest turn before continuing. A completed response can be restored. An interrupted turn may require a new request on the same thread and additional account usage. Isolated checks may run again. Unavailable or changed threads require a fresh attempt. Chat and routing remain ephemeral.

Codex receives the task, an eligible path inventory and bounded text from committed files. Planned paths help prioritize context. A repository run explicitly allows selecting other eligible source files. The worker can request more files, add files and propose edits across up to 24 files. It cannot delete files, modify existing recognized tests or use a host shell. Protected files, hidden directories, binaries, detected secrets and files over 64 KiB are excluded. Uncommitted edits stay private.

### Automatic project checks

**Run Codex on repository** starts setup, builds and tests from the board. The first run downloads the toolchain and public dependencies. Docker caches a separate image keyed by the runner and dependency metadata. The board reports setup, execution and repair progress. Expand **Build and test results** in the review to see the commands that passed.

- **Node** uses npm ci with a public registry lockfile (v2 or v3), or npm install for supported numeric dependency ranges without a lockfile. Installation scripts are disabled. GraphSync runs declared `npm run build` and `npm test` scripts. When a test script is absent, it looks for Node test files. Playwright test scripts select the Chromium runner.
- **Python** uses Python 3.13 with uv. It supports frozen public PyPI locks or pinned wheel requirements. It builds a wheel when a supported build backend is specified, otherwise checks compilation. It runs pytest or unittest discovery.
- **Isolation** keeps networked dependency setup separate from source. Project scripts run without external networking, host mounts or account credentials. The offline runner includes committed build inputs that may be excluded from model context. Hidden and protected paths, symlinks and uncommitted edits are excluded. Public registries receive dependency requests. Private registries, npm workspaces, external services and unsupported manifests require separate setup.
- **Repair** gives Codex a filtered diagnostic excerpt and the previous candidate. A run allows up to four corrections within nine model turns. Repeated edits, unavailable infrastructure and exhausted budgets stop the run. Failures without a supported test command cannot produce a passing review. Review and integration remain separate. GraphSync checks the approved branch against the fingerprint of every tested file before accepting the result.

The optional `GRAPHSYNC_REPAIR_SMOKE=1` test injects a wrong first edit and uses the signed-in Codex client to fix the real npm failure on a disposable repository.

For optional live testing, set `GRAPHSYNC_CODEX_SMOKE=1` for the live board Playwright suite, or `GRAPHSYNC_HARNESS_SMOKE=1` for the backend dual-client test. Both use disposable Git data and consume provider usage.

## Review a local coding proposal

Start a plan in the local board. Choose a ready task on the integration branch with **both** the source and its sibling test listed as exact planned paths. Use a standalone Python module with a standard-library `test_*.py` unittest, or a JavaScript module with a `*.test.js`, `*.test.cjs` or `*.test.mjs` Node test. The test should import the module and assert the required behavior. Commit both files before starting the run.

For the Ollama option only, use a trusted service on loopback port 11434 with `ministral-3:3b` installed. All choices need a local Linux Docker engine. The pinned Node 22 image is prepared on first use. The checker uses the image's Node or system Python 3.11. It installs no dependencies and has no network access. From `backend`, list ready tasks and substitute the printed IDs and your actual paths and symbol in the example.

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
