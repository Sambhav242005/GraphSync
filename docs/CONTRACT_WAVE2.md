# Wave 2 ownership (lead-frozen)

Base: `2298b10` on `codex/full-factory-build`. Read this before editing.

## Shared rules
- Lead owns `backend/app/main.py`, `backend/app/contracts/`, `backend/app/db/database.py`, `frontend/lib/api.generated.ts`, `frontend/lib/client.ts`, `frontend/app/workspace.tsx`, `frontend/app/api/workspace/[...path]/route.ts`, `frontend/playwright.config.ts`, `docs/TODO.md`, lockfiles and merges.
- Agents own only new files listed below. Return exact wiring steps; do not edit shared files; do not commit; do not mark TODO tasks complete.
- All routine tests offline. No secrets, no arbitrary shell, no cross-branch fact union, no destructive Git operations.

## Agent E — execution runtime (T13, T14, T30, T31, T32)
Owns: `backend/app/execution/`, `backend/app/api/execution_api.py`, `backend/tests/test_execution.py`.
Build: typed worker adapter with allowlisted argv and bounded env, session lifecycle, cancellation, usage truthfulness; dispatcher for ready tasks with branch snapshot + minimum capability set; isolated test runner capturing raw evidence and exit status; repair/retry and merge gating with branch-local vs integrated state. Provider must be injectable so no real Codex process is required in tests.

## Agent C — capabilities and decisions (T34, T37, T38, T39)
Owns: `backend/app/capabilities/catalog.py`, `backend/app/capabilities/prefilter.py`, `backend/app/api/catalog_api.py`, `backend/tests/test_catalog.py`, `frontend/app/capabilities.tsx`, `frontend/app/capabilities.css`, `frontend/tests/capabilities.spec.ts`.
Build: compact catalog metadata with hash/version/health, deterministic policy prefilter and JEV-style candidate selection, minimum capability manifest, lazy schema/skill loading, revocation refresh, log triage/clarification records, and a UI showing catalog/granted/exposed/used plus denial reasons. Never expand authority from skill content.

## Agent K2 — knowledge completion (T19, T23, T24, T25, T26, T27)
Owns: `backend/app/api/sql_api.py`, `backend/app/knowledge/manifests.py`, `backend/app/knowledge/retrieval.py`, `backend/tests/test_knowledge_completion.py`, `frontend/app/living.tsx`, `frontend/app/living.css`, `frontend/app/sql.tsx`, `frontend/tests/living.spec.ts`.
Build: System/Feature/Code human-readable architecture view with evidence drilldown, branch compare and history; read-only scoped SQL over allowlisted materialized views; compact agent manifests with branch subscriptions/deltas/acks; retrieval router that combines facts, graph and Ask Knowledge with abstention. Keep every view bound to exact ref/commit and never show unmerged facts as current on main.

## Verification
Each agent runs its focused backend tests and `npx tsc --noEmit` for owned UI. Return changed paths, wiring steps, test output, known gaps and contract changes (none allowed unless flagged for lead approval).
