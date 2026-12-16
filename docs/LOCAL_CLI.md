# Optional single-file commands

For repository-wide work, use the [Codex board workflow](CODEX.md). The commands below support a separate workflow for small local examples.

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
