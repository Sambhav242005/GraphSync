# Codex on the task board

1. Open the project board and select the branch. Use **Chat with Codex** to ask a question or create a task. For example, ask “Create a task to fix rounding in the invoice total and add a regression test.” Check the proposed title and acceptance criteria and choose **Create and run** to start immediately or **Approve and create task** to queue it for later. You can also use **Plans** and leave planned paths empty.
2. New tasks default to your signed-in Codex account, including tasks created via the API without a harness. To start an existing task, open a ready coding task. Select **Codex** and click **Run Codex on repository**. The task runs in the background on its pinned commit. You can leave the card and come back. Only use this with repositories you are authorized to share with the provider.
3. Select **Review checked changes**. Inspect every changed file, the tests and the skills included in the request. **Reject proposal** leaves Git unchanged. **Commit to new branch** creates a local review branch, then GraphSync checks the committed revision. If branch verification was interrupted, use **Retry branch verification**.
4. For a dedicated integration branch choose **Review local merge**. Check the destination, revision and diff, then choose **Approve local merge**. GraphSync verifies the candidate, updates only the dedicated local target and refreshes the board. A target advanced through approved GraphSync merges gets a fresh candidate and a new approval. Changes made outside that history require a new task on the new revision. No remote is updated.

On restart the local server checks for interrupted runs. A saved proposal returns to review. A running repository attempt with a saved checkpoint can reconnect to the same Codex thread. A recorded verification is restored only when its task, attempt, snapshot, turn and proposed changes match. A failed check supplies its saved diagnostic for the next repair. A check interrupted before its result was saved may run again in a fresh container. If there is no checkpoint or checked proposal, the attempt fails and can be retried within its budget. GraphSync checks previously approved publications against Git without replaying the merge. **Recover interrupted run** is a manual fallback.

When a dependency merges, start the newly ready task on the updated dedicated branch. GraphSync accepts a changed input only through a chain of approved local merges and records the exact revision used by the new attempt. Existing attempts keep their original inputs.

Codex uses the existing ChatGPT login of the desktop user running GraphSync. Use a native Codex client on PATH with App Server stdio and dynamic tool support (tested with 0.177.4). Sign in once. Start Docker with Linux containers and BuildKit enabled. GraphSync prepares the project runner automatically. Standalone tests without a package manifest use the same pinned Node 22 image as the project runner. GraphSync downloads it from the public registry when missing, before receiving any repository files. Ollama can rank source candidates and classify intent locally. Codex still implements the task. Hosted deployments cannot access the local worker. Provider quotas and retention apply.

## Schedule parallel Codex work

Choose **Codex workers → View queue** on the board. The branch and Run filters set the initial scope. Select **Include all project branches** to review tasks on other branches. Confirm **Schedule tasks** for the displayed Codex tasks. No terminal, file selection or test selection is required. New tasks require a separate approval.

The local service has two repository worker slots shared by scheduled and manually started tasks. Single-use approvals expire after 24 hours. Each batch supports up to 50 tasks. The queue survives a restart and waits for dependencies to merge. Two independent tasks can run together on separate branches or on the same managed integration commit. On a shared commit, finish or dismiss both proposals before merging. Review the changes one at a time. After the first merge, open the second task and choose **Review local merge** to check the combined revision. An old approval cannot publish it. Conflicts stay blocked for a repair. Keep the local services and Docker running. **Clear queue** withdraws pending approvals in the displayed scope. Stop an active worker from its card.

The scheduler never commits, merges or pushes automatically. Pause, cancel, reassignment, changing the harness or changing dependencies removes a pending approval. Clear and reschedule a blocked item after correcting the issue. An ordinary retry needs a new approval. A checked repair option authorizes one follow-up attempt.

## Repair a failed branch or local merge

**Queue one Codex repair** is checked by default on branch approval and merge review. It authorizes one fresh attempt on the same task if a reviewed branch fails its checks, combined checks fail, or the approved changes conflict. Clear the checkbox to inspect the failure before choosing **Repair with Codex**. The original branch and evidence are retained. A repair uses the latest approved target, a fresh scoped permission and the task's remaining attempt budget. It cannot commit or merge without a new review. Use **Clear queue** to withdraw an unstarted repair. Dependent tasks wait for the repaired change to merge.

## Worker permissions

Open **Permissions** in a project to see the latest 100 Codex repository grants at the selected branch and commit. **Check local tools** checks the native client, ChatGPT sign-in and local Docker engine without sending a prompt. The grant details separate selected capabilities, granted access, what was sent with an accepted turn and observed use. Skill exposure cannot prove that Codex followed the instructions.

The project policy applies to every branch. Disable repository runs and code questions, exclude reviewed skills, restrict extra file requests to 0–24 or set a 5–40 minute deadline. The initial context includes eligible excerpts even with zero extra reads. Resolve active work and pending reviews before saving. A policy change clears pending scheduling approvals. It cannot grant a worker direct shell, network, MCP or publishing access. **Revoke access** prevents the next call or recovery of an active grant. A step in progress may finish. Revocation cannot recall previously shared data.

## Board chat and project skills

Chat sends up to 12 recent messages, branch card metadata, selected acceptance criteria, selected run status or check summaries and eligible project skills. Select a running or reviewed card to ask about progress, commands or repairs. The browser tab keeps the 12 most recent accepted messages for each project revision in session storage. Reloading restores text only. Pending actions and failed prompts are excluded. **New chat** clears the current revision's history. Codex can propose creation, pause, resume, retry, cancel, switching to Codex and starting repository work. Confirm each proposal in chat. The scheduler checks the task version and state again.

Select **Ask about code** in chat for read-only questions. Mention a function or file to find closer matches. GraphSync searches the committed branch snapshot and sends up to four eligible excerpts to Codex. Expand each citation for the path, line numbers and actual source. This mode excludes working directory edits, chat history, skill instructions and task actions. Only the latest answer stays in the open board. Check the cited code before relying on a model interpretation.

In **Project skills**, enable a committed `SKILL.md` on the selected branch. System 1 ranks enabled skills for each request. GraphSync loads up to three relevant skills within 16 KiB. A question about enabled skills can include up to six. Oversized, sensitive and stale instructions are skipped. Look for **Loaded skills** after a reply or in the review. This confirms inclusion in context. A model can still ignore an instruction. These settings are separate from personal skills installed outside the project.

## Inspect evidence and steer a running task

**Architecture** indexes the selected Git commit. Browse a directory, choose a file, and open an exact symbol under **Code**. Use **Compare with** to inspect differences in source, definitions, inputs and revision-specific decisions. **Revision history** opens saved explanations in read-only mode. **Export Markdown** downloads a snapshot with its source references and commit. An incomplete index is labeled. Static explanations cannot establish which code ran.

**Decisions** lets you record, revise or retract a requirement. The default is the selected branch at its current commit. Choose **Share across all branches** only for rules that should follow the entire project. Conflicting versions on the same topic are flagged. Affected Codex workers receive changed decisions at the next turn. Outdated proposals cannot be approved or integrated.

**Evidence & SQL** answers questions about requirements, checks and static behavior locally. Source questions use signed-in Codex. A question cannot modify the board. Expand **Available tables** for the four read-only projections, or use the example query. Results are capped at 100 rows and 64 KiB.

## Choose a coding model

The local server uses the signed-in client's default model unless the operator sets GRAPHSYNC_CODEX_MODEL in the server process environment. Set GRAPHSYNC_CODEX_EFFORT to request a specific reasoning effort. For example, use gpt-6.1-sol and low when the account offers that combination. Restart the local launcher to apply changes. This affects board chat and repository sessions for that server. It leaves the global Codex configuration and System 1 routing unchanged.

GraphSync stops before sending the task if the native client reports a different model or effort. Checkpoints retain the requested effort and confirmed model. Restore the original profile before resuming an interrupted task.

## What the agent receives

Task briefs, acceptance criteria, file inventories, source, approved skill excerpts and repair feedback use plain text. GraphSync sends raw code in delimited blocks, retains evidence IDs and keeps receipt digests locally. Codex still uses JSON-RPC for transport, typed tool arguments and a validated response schema. Code from a JSON file is preserved verbatim. A reduction in input size depends on the actual content.

Open **View project graph** on the board for a project overview, then select a file or a test and choose **Inspect source**. Inferred feature names come from a matching local feature map when available. Test names describe expected behavior. **Verification** shows recorded outcomes. Completed cards stay on their target branch when another branch points to the same commit.

## System 1 routing

Open **System 1** below a chat reply or in **Review checked changes** to see the route, model, selection method and elapsed time. The review keeps decisions for the initial implementation and each repair. Routing token totals appear only when reported by the named provider. Local tokens do not consume Codex quota.

The desktop launcher defaults to `GRAPHSYNC_SYSTEM1=ollama` and `GRAPHSYNC_OLLAMA_DECISION_MODEL=d1:latest`. A compatible decision model must already be installed. GraphSync sends the bounded request or filtered diagnostic and the allowed route descriptions to the local Ollama decision endpoint. D1 picks one strategy. Deterministic ranking keeps up to eight relevant files or tasks and matches approved skills. If the local model is missing, offline, returns an invalid choice or abstains, the router uses local rules. It never retries through a cloud model. Your existing Codex account still handles chat answers, implementation and repairs.

The standalone API retains its existing `GRAPHSYNC_SYSTEM1=codex` default. This mode uses a separate low-effort Codex classification request per chat message, repository attempt and repair. This consumes account quota. The router chooses an available model ending in `-mini` or `-luna` with low effort support. It receives limited skill descriptions and task labels or eligible paths. Only the coding session receives selected skill instructions and repository file bodies.

The router can prioritize files, suggest a strategy and narrow the tools offered to Codex. It cannot switch your harness, approve an action or change test results. If the router fails, abstains or has no compatible model, GraphSync identifies the local fallback. Set `GRAPHSYNC_SYSTEM1=local` on the backend to use local rules for every decision. Cloudflare ranking in Project skills remains a separate opt-in action.

## Repository execution limits

Choose **Stop Codex run** to cancel a running repository task, or ask chat to cancel it and confirm the proposal. GraphSync closes the Codex session and discards pending edits. An active Docker step can finish first. The card stays running until the worker exits. Cancellation is terminal for that task. The local API uses one process for live controls.

If **Codex needs clarification** appears, open the paused task. Answer the question and choose **Answer and continue**. The worker releases its slot while waiting and can ask once per attempt. Your reply stays with the attempt, goes to the existing Codex thread and grants no permissions. Answer within the original run window. Dismissal or timeout ends the attempt so you can retry. Independent branches keep running.

Each repository attempt opens a persistent Codex thread. The Codex client stores its history locally, which can include eligible source and diagnostics. GraphSync stores a recovery checkpoint in the workspace database until the attempt stops or enters review. Protect both storage locations. It retains context through file reads, edits and repairs until the attempt ends. Retrying opens a new thread. GraphSync keeps the review, session counts and verification evidence locally. The review shows the implementation model and last turn’s reported thread token total separately from routing usage. After a disconnect or server restart, GraphSync can reconnect twice within the original run window (40 minutes by default). It checks the account, task, policy, model, branch, skills, thread and latest turn before continuing. A completed response can be restored. An interrupted turn may require a new request on the same thread and additional account usage. Isolated checks may run again. Unavailable or changed threads require a fresh attempt. Chat and routing remain ephemeral.

For repository work, the controller reads the committed Git tree locally. It filters protected files, hidden directories, binaries, detected secrets and files over 64 KiB. Uncommitted edits stay private. Local inventory limits are 8,000 eligible files and 48,000,000 bytes. The separate build sandbox has its own input limits.

The worker uses the same Python and JavaScript/TypeScript structural observations as Living architecture. A task projection can reach beyond the display limit. GraphSync reuses unchanged Git objects on the same project and branch, with up to two extended indexes in memory. Each extended index permits 512 records per file and 150,000 in total. With `GRAPHSYNC_SYSTEM1=ollama`, the local model chooses among up to twelve candidate labels. Deterministic ranking covers unavailable or abstaining models. Test calls, matching imports and direct dependencies are heuristic links. Missing symbols or an unavailable index trigger bounded keyword and line selection. Small files may fit in full.

The first worker prompt lists at most twelve paths. Each turn includes at most 16 KiB of source with at most 8 KiB per path. If all selected graph excerpts fit, the native read tool stays off. Additional reads are restricted to listed paths and candidate additions under the project grant. Native tool output has a separate 16 KiB cumulative limit. The controller checks a conservative 32 KiB limit for supplied text, instructions and schemas before each submission and stops additional turns at a reported thread usage of 64,000 tokens. Provider overhead and generated output can take a thread over that threshold.

Codex may propose up to 24 changed files. Replacements must match uniquely inside reviewed excerpts. Existing recognized tests remain read-only. No deletion or host shell is allowed. During a repair on the same authenticated thread, the worker keeps the exact source ranges it authored or reviewed. It receives filtered diagnostics and new decisions. GraphSync resends source if the edit was normalized, a range cannot be reconstructed exactly or the worker makes an authorized refresh request. Full sanitized verification logs stay in the evidence record. A changed worker prompt invalidates older interrupted checkpoints.

### Routing and cache accounting

Local System 1 uses the work title and the relevant behavior requirements. A clear implementation request with a separate testing checklist excludes the tests-only route. The full acceptance criteria still go to the coding model. The worker puts approved advisory skills and selected excerpts in deterministic path order before task-specific instructions and diagnostics. This keeps identical source blocks reusable without adding padding or sharing a task history.

Before starting or resuming a thread, GraphSync checks the effective Codex skill catalog for its isolated working directory. If any host skill is enabled, it restarts the child process with all listed host skills disabled and verifies again. An unverified catalog blocks the request. This leaves account settings untouched. Project skills still require explicit approval through GraphSync. Previously saved sessions can already contain older instructions.

A repair reuses the active thread. Separate tasks always get separate threads. The provider determines which prompt tokens are cached. The installed App Server may expose no shared cache key. Matching text alone does not establish a hit. Check `coding_first_turn_usage` separately from `coding_usage` in the repository check receipt. The first figure includes any tool calls within the first turn. It stays unknown for missing telemetry or older checkpoints. The local verification receipt includes validated cumulative input, cached input and output counts when the server supplies them. Subtract cached input from the last total to compare usage excluding cache hits. Missing cache counts stay unknown. To measure a repair alone, subtract the preceding cumulative counters.

## Automatic project checks

**Run Codex on repository** starts setup, builds and tests from the board. The first run downloads the toolchain and public dependencies. Docker caches a separate image keyed by the runner and dependency metadata. The board reports setup, execution and repair progress. Expand **Build and test results** in the review to see the commands that passed.

- **Node** uses npm ci with a public registry lockfile (v2 or v3), or npm install for supported numeric dependency ranges without a lockfile. Installation scripts are disabled. GraphSync runs declared `npm run build` and `npm test` scripts. When a test script is absent, it looks for Node test files. Playwright test scripts select the Chromium runner.
- **Python** uses Python 3.13 with uv. It supports frozen public PyPI locks or pinned wheel requirements. It builds a wheel when a supported build backend is specified, otherwise checks compilation. It runs pytest or unittest discovery.
- **Isolation** keeps networked dependency setup separate from source. Project scripts run without external networking, host mounts or account credentials. The offline runner includes committed build inputs that may be excluded from model context. Hidden and protected paths, symlinks and uncommitted edits are excluded. Public registries receive dependency requests. Private registries, npm workspaces, external services and unsupported manifests require separate setup.
- **Repair** gives Codex a filtered diagnostic excerpt and the previous candidate. A run allows up to four corrections within nine model turns. Repeated edits, unavailable infrastructure and exhausted budgets stop the run. Failures without a supported test command cannot produce a passing review. Review and integration remain separate. GraphSync checks the approved branch against the fingerprint of every tested file before accepting the result.

The optional `GRAPHSYNC_REPAIR_SMOKE=1` test injects a wrong first edit and uses the signed-in Codex client to fix the real npm failure on a disposable repository.

For optional live testing, set `GRAPHSYNC_CODEX_SMOKE=1` for the live board Playwright suite, or `GRAPHSYNC_HARNESS_SMOKE=1` for the backend dual-client test. Both use disposable Git data and consume provider usage.
