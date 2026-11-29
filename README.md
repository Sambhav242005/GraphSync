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

From `backend`, run `uv run --locked python -B -m unittest discover -s tests -v` to validate the contracts offline. Start the API with `uv run --locked uvicorn app.main:app --host 127.0.0.1` and request `/api/v1/health`.

In another terminal, start the frontend with the labeled fixture board enabled.

```powershell
cd frontend
$env:GRAPHSYNC_FIXTURES = '1'
npm.cmd run dev
```

Open [the local workspace](http://127.0.0.1:3000). Changing the project or branch snapshot changes the board's scope. Tasks come from fixtures until the project and task APIs are connected. The connection indicator checks the live local API on port 8000.

Run `npx playwright install chromium` once, then `npm.cmd test` from `frontend` to verify navigation, keyboard focus, snapshot isolation, and error states against local servers. Run `npm.cmd run build` for a production build.

Run `uv run --locked python -B -m app.integrations` from `backend` to check the local parser and RTK dependencies. The [integration guide](backend/app/integrations/README.md) describes the optional Gemini smoke test.

Regenerate the frontend API types from `backend` after changing a shared wire contract.

```powershell
uv run --locked python -B -m app.main | ..\frontend\node_modules\.bin\openapi-typescript.cmd --output ..\frontend\lib\api.generated.ts
```
