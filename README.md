# GraphSync

GraphSync is a local Kanban board for running Codex on Git repositories. Describe a change in chat, review the proposed task and let Codex find the files, implement the change and run the project's checks. Each task keeps its branch, commit, diff and verification results together.

[Windows setup](docs/WINDOWS.md) · [Codex guide](docs/CODEX.md) · [Development](#development) · [Architecture](docs/ARCHITECTURE.md)

![GraphSync showing three tasks on the stock-alerts branch with a selected task ready to run in Codex](docs/images/board.png)

*The board connected to a disposable inventory repository during a Playwright test.*

## Start locally

For repository work, install Git and Docker Desktop with Linux containers and BuildKit. Sign in to the native Codex client with your existing account. Board chat and coding use that account. Ollama and hosted API keys are optional.

- **Windows x64 package** — Extract the complete ZIP into a writable folder, then double-click **Start GraphSync.cmd**. The package includes Python, Node.js and the web build. See the [Windows guide](docs/WINDOWS.md) for upgrades and backups.
- **Source checkout** — Install dependencies once using the [development instructions](#development). On Windows, double-click **Start GraphSync.cmd** to build and open the board.

The desktop launcher opens [Projects](http://127.0.0.1:3052/projects) and runs the API on loopback port `8052`. Use **Stop GraphSync.cmd** after active work finishes. Closing the browser leaves the services running.

## Run your first task

1. Choose **Register project** for an existing Git checkout or **Import from GitHub** for a public repository. Select **Create a dedicated local integration branch** to merge from the board while keeping your checked-out branch in place.
2. Open **Permissions → Check local tools**. Confirm that Codex is signed in and Docker is available.
3. On **Task board**, select a branch and open **Chat with Codex**. Try “Create a task to prevent duplicate restock alerts when an event is retried. Add a regression test.”
4. Review the acceptance criteria and choose **Create and run**. For an existing ready task, select **Codex → Run Codex on repository**.
5. Open **Review checked changes** to inspect the patch and test results. **Commit to new branch** creates a local review branch. **Review local merge** and **Approve local merge** handle integration separately.

GraphSync never pushes task changes to a remote automatically. A passing test alone does not authorize a commit or merge.

## Work from the board

| Goal | Where to go |
| --- | --- |
| Schedule independent work | **Plans** and **Codex workers → View queue**. Up to two workers run concurrently. Dependencies wait for local integration. |
| Resume interrupted work | **Workforce** shows sessions and **Decisions** collects questions. On restart, GraphSync checks whether the original Codex thread and checkpoint are still valid. |
| Check what reached Codex | **Project skills** pins reviewed instructions. **Loaded skills** shows delivery. **System 1** shows the routing model or local fallback. |
| Understand a change | **Branches** compares Git history and files. **Knowledge graph** indexes a revision and links symbols to source. **Architecture** and **Evidence & SQL** let you inspect the supporting evidence. |
| Diagnose failures | **Verification** shows commands, results and available previews. Codex can repair failed checks within the attempt budget. A new patch needs another review. |

**Chat with Codex** on the board can propose task changes for your confirmation. The separate **Project chat** page uses an optional OpenAI-compatible provider configured under **Settings**. See [integrations](docs/INTEGRATIONS.md) for local model features, skill sources and MCP.

## Reviewing task evidence

Open **Verification**, select the task run and use **Show log** for the actual test output. **Revision and evidence hashes** identifies the commit, checked inputs, record and available output hashes. A proposal describes edits on top of its base. A matching input fingerprint allows the committed branch to reuse that evidence. A run marked **Captured** only has preview evidence.

For supported single-root web projects, new repository tasks require desktop, tablet and mobile captures with no reported page or request errors. GraphSync pairs them with the committed task base when that base has a supported page. New sites have no earlier screen. The comparison highlights changed pixels in orange at the same screen size. For earlier runs, select another verified commit under **Compare with a committed preview**. Page-load images alone cannot verify a keyboard shortcut or a save action. Include a runnable interaction test in the acceptance criteria.

With local System 1 enabled, GraphSync ranks candidate definitions on the pinned branch and asks the local model to select a symbol. The worker uses graph edges, imports and test calls to collect related code. Codex receives a short path list and line ranges. If the model abstains, deterministic scoring takes over. If no symbol matches, GraphSync selects bounded text excerpts. See [repository execution limits](docs/CODEX.md#repository-execution-limits) for disclosure limits and supported languages.

GraphSync verifies that the worker process has no enabled host skills before opening a Codex thread. Approved project skills and selected excerpts come first in the prompt. Each task keeps its own history. Repository workers use text responses with local schema validation. Follow-ups send only changes to previously acknowledged graph context. Verification receipts separate first-turn and cumulative usage so you can check cache hits.

A queued repair can resume the same Codex thread after review when the original task, revision and permissions still match. To report a failed check before committing, open **Review checked changes → Report a failed check → Repair in the same session**. Each repair uses a task attempt and returns to review.

On a resumed thread, GraphSync reuses reviewed source and exact edits. It groups repeated pytest failures when the summary includes enough detail and keeps the full sanitized log in **Verification**. The worker can request fresh source within its permissions.

If an edit fails to match, GraphSync rejects the batch and reports the edit number, path and match count. It includes a nearby excerpt when it can locate a unique anchor. Repeating the same rejected batch on unchanged files stops the attempt. See [repository execution limits](docs/CODEX.md#repository-execution-limits) and [cache accounting](docs/CODEX.md#routing-and-cache-accounting).

## What did a multi-file task cost?

In one Pygments feature comparison, GraphSync used **10,733 tokens** and standalone Codex used **11,789** after subtracting cached input. Both ran Sol 6.1 at low effort and passed the same 140 targeted checks.

GraphSync saved 2,225 tokens on the initial implementation and spent 1,169 more on repairs, for a **net saving of 1,056 tokens (8.96%)**. Initial cache hits differed. This single run cannot predict costs for other projects. See the [per-turn measurements and failed checks](docs/CODEX_BENCHMARK.md#pygments-repair-comparison).

## Execution limits and privacy

- Supported checks cover Node.js with npm and Python with uv or pinned wheel requirements. GraphSync prepares public dependencies, then runs supported builds and tests offline in Docker. Private registries, npm workspaces and tests requiring external services need separate support.
- A worker reads eligible committed files and can propose changes across up to 24 files. Existing recognized tests, protected paths and uncommitted edits are excluded from edits. Read the [execution and repair limits](docs/CODEX.md#repository-execution-limits) before scheduling work.
- Eligible source, task context, enabled skills and filtered diagnostics can go to your Codex account. Routing requests can consume additional quota. Only use repositories you are authorized to share.
- Keep the desktop services on loopback for one trusted user. Stop the app and back up `.graphsync/` before upgrading. The first launch migrates the database. Each installation has its own data directory.

## Development

For a Windows source checkout, install Git, Python 3.12, uv, Node.js, npm and PowerShell 7.2 or newer. See [tested versions](dependencies.lock.yaml).

```powershell
git clone https://github.com/Sambhav242005/GraphSync.git
cd GraphSync
uv sync --locked --project backend
npm.cmd ci --prefix frontend
.\scripts\dev.ps1
```

The development servers use [port 3000](http://127.0.0.1:3000/projects) and [API port 8000](http://127.0.0.1:8000/docs). The launcher creates a temporary API token. See [.env.example](.env.example) for process settings. Use `.\scripts\dev.ps1 -Fixtures` for a labeled sample board.

### Checks

Run these from the repository root. Install the Playwright browser once before running browser tests.

```powershell
Push-Location backend
uv run --locked python -B -m unittest discover -s tests -v
Pop-Location
npm.cmd run build --prefix frontend
Push-Location frontend
npx.cmd playwright install chromium
npm.cmd test
Pop-Location
```

For focused browser checks, set `GRAPHSYNC_TEST_LIVE` to `integration` for branch, permission and evidence workflows or `1` for the live board. Run `npx.cmd playwright test` from `frontend`, then clear the variable. The [Playwright configuration](frontend/playwright.config.ts) lists other suites. Live provider tests require explicit opt-in and may consume quota.

Regenerate the frontend API types from `backend` after changing a shared wire contract.

```powershell
uv run --locked python -B -m app.main | ..\frontend\node_modules\.bin\openapi-typescript.cmd --output ..\frontend\lib\api.generated.ts
```

## Further reading

- [Windows build evidence](docs/RELEASE.md) and [QA report](docs/QA_REPORT.md) describe specific tested revisions.
- [Real PR benchmark](docs/REAL_PR_BENCHMARK.md), [recorded measurements](docs/benchmarks/pr108-summary.json) and [limitations](docs/UNSUPPORTED.md) cover an experiment on one pinned pull request.
- [Product specification](docs/SPEC.md), [design](docs/DESIGN.md), [decisions](docs/CONTEXT.md), [implementation plan](docs/PLAN.md) and [task history](docs/TODO.md) document the project.
- [Single-file CLI](docs/LOCAL_CLI.md), [Embarko deployment](docs/EMBARKO_DEPLOYMENT.md), [agent instructions](AGENTS.md) and [third-party notices](THIRD_PARTY_NOTICES.md).
