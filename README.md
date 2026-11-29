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

Open the workspace and register an existing repository with its absolute path and integration ref, such as `refs/heads/main`. The board reads tasks from the selected Git snapshot and SQLite. Draft and approve plans through the local API to create real tasks. Set `GRAPHSYNC_API_TOKEN` before launching if you also want to use the authenticated API directly. The launcher otherwise creates a temporary token shared only by the two local server processes. [Local workspace](http://127.0.0.1:3000) · [API docs](http://127.0.0.1:8000/docs)

Use `.\scripts\dev.ps1 -Fixtures` for a labeled sample board. Install Chromium once with `npx playwright install chromium`. Run `npm.cmd test` from `frontend` for fixture checks or set `GRAPHSYNC_TEST_LIVE=1` to test against a temporary Git repository and SQLite database. Run `npm.cmd run build` for a production build.

Run `uv run --locked python -B -m app.integrations` from `backend` to check the local parser and RTK dependencies. The [integration guide](backend/app/integrations/README.md) describes the optional Gemini smoke test.

Regenerate the frontend API types from `backend` after changing a shared wire contract.

```powershell
uv run --locked python -B -m app.main | ..\frontend\node_modules\.bin\openapi-typescript.cmd --output ..\frontend\lib\api.generated.ts
```
