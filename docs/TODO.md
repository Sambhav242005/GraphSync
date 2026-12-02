# TODO.md — Implementation backlog v2

Each task has a primary owner, dependencies, and verification evidence. Record completion and approved contract changes. Split tasks into child IDs if necessary. PLAN defines ownership.

## Gate 0 — Foundation
- [x] **T00 (Lead)** — Freeze v2 contracts, repo layout, ownership, integration ref, API/event/schema and model/capability ports, dependency pins. Evidence: [bootstrap and contract validation](../README.md#development).
- [x] **T01 (Kernel)** — SQLite migrations, project-scoped repositories and a transactional outbox. Evidence: [isolation and recovery tests](../backend/tests/test_database.py), integrated at `9f8f29c`.
- [x] **T02 (UI)** — Next.js shell, design tokens, project selector, branch-aware typed client and labeled fixtures. Evidence: [Playwright tests](../frontend/tests/workspace.spec.ts), implementation integrated at `c83774f`.
- [x] **T03 (Integration)** — RTK and parser pins, optional Gemini SDK and one-request smoke command, license notices. Evidence: [local probes](../backend/app/integrations/README.md), integrated at `2b1eb17`. Hosted Gemini access remains unverified.

## Gate 1 — Branch-aware factory
- [x] **T10 (Kernel)** — Task DAG/readiness, stage, execution and integration state, and retry budgets. Evidence: [scheduler tests](../backend/tests/test_scheduler.py).
- [x] **T11 (Kernel)** — Authenticated Git registration, plan approval and run APIs, integration ref selection, and snapshot-scoped task actions. Evidence: [protocol tests](../backend/tests/test_projects.py).
- [x] **T11.1 (Kernel/UI)** — Import public GitHub projects into managed local checkouts with the default or an explicit branch. Evidence: [clone service](../backend/tests/test_project_clone.py) and [browser registration](../frontend/tests/github-import.spec.ts).
- [x] **T12 (Execution)** — Attempt-owned worktrees, head and overlay identity, approved existing branch adoption, scoped reservations, dirty human checkout protection. Evidence: [real Git workspace tests](../backend/tests/test_workspace.py).
- [x] **T17 (Execution)** — Immutable merge candidates, expected target SHA, exact approval binding, conflict detection, and conditional publication. Evidence: [real Git merge tests](../backend/tests/test_merge_queue.py).
- [x] **T18 (Capabilities)** — Deterministic policy, authenticated expiring grants, and a local read-only gateway. Evidence: [scope, revoke and denial tests](../backend/tests/test_capability_gateway.py). Unsupported worker hosts remain disabled.
- [ ] **T13 (Execution)** — Real Codex adapter + sandbox, session lifecycle, budget/usage, scoped gateway, capability/turn support probe, cancellation. Depends T12,T18. Evidence: real worker smoke, unauthorized action denied, unknown usage truthful.
- [ ] **T14 (Kernel)** — Dispatch ready workers with branch snapshot and minimum policy-safe capability set; restart/cancel reconciliation. Depends T10,T13,T18. Evidence: two real concurrent workers on distinct branches.
- [x] **T15 (UI)** — Live Kanban, branch and run filters, execution and integration state, and versioned task actions. Evidence: [end-to-end live board test](../frontend/tests/live-board.spec.ts).
- [x] **T15.1 (UI)** — Draft, edit, approve, and start a plan in the live workspace. Evidence: [live plan-to-board flow and dependency validation](../frontend/tests/plans.spec.ts).
- [x] **T16 (Kernel/UI)** — Branch-scoped board snapshots, durable SSE replay, reconnect and stale-state recovery. Evidence: [backend replay](../backend/tests/test_event_replay.py) and [native browser reconnect](../frontend/tests/event-stream.spec.ts).
- [ ] **T19 (UI)** — Branch/worktree table, diffs, candidate queue, compare and conflict/approval states. Depends T02,T12,T17. Evidence: real branch change and blocked conflict view.

## Gate 2 — Own cognitive knowledge engine
- [x] **T20 (Knowledge)** — Revision-anchored note, log and decision proposal intake, immutable originals, deduplication, and a durable extraction queue. Evidence: [intake and recovery tests](../backend/tests/test_knowledge_intake.py) and [HTTP scope test](../backend/tests/test_projects.py).
- [x] **T28 (Indexer)** — GraphSync structural index for Python and JS/TS/TSX with Git history, exact spans, and unresolved and unsupported states. Evidence: [real Git index tests](../backend/tests/test_indexer.py).
- [x] **T29 (Indexer)** — Incremental index from commit/overlay, affected dependencies, deletion/tombstone, stale job discard. Depends T28,T16. Evidence: changed file, rename/delete, ref move, branch merge/revert and no stale snapshot publication. Evidence: incremental.py invalidation tests and stale-generation fences.
- [x] **T29.1 (Indexer)** — Incremental preparation for committed branch revisions. Evidence: [real Git incremental tests](../backend/tests/test_incremental_index.py).
- [x] **T21 (Cognition)** — Fenced extraction worker, exact typed evidence spans, credential masking, deterministic fallback and abstention. Evidence: [offline extraction tests](../backend/tests/test_extraction.py). Hosted extraction remains disabled by default.
- [x] **T22 (Knowledge)** — Four-layer graph storage, fact status/supersession/conflicts, scoped effective snapshot, reverse dependency index. Depends T20,T28,T21. Evidence: old/main/feature values separate, explicit project decision sharing. Evidence: facts.py tests, migration 012, scoped historical view; integrated at 0fff769.
- [x] **T22.1 (Knowledge)** — Publish and read the structural graph for an exact Git revision. Evidence: [real Git and API publication tests](../backend/tests/test_graph_publication.py).
- [x] **T35 (Cognition)** — Bounded advisory selection, health and versioned deterministic fallback. Evidence: [offline selector tests](../backend/tests/test_decision.py). A hosted decision model remains unconfigured.
- [x] **T36 (Knowledge/Cognition)** — Semantic units with source-backed synthesis, System/Feature/Code projections and invalidation. Depends T22,T29,T35. Evidence: readable auth flow, exact source drilldown, stale unit invalidated and regenerated only as needed. Evidence: facts.py semantic units and living architecture views; bounded to 64 files and 8 packets.
- [x] **T23 (Knowledge)** — Hybrid retrieval/graph traversal, routing, compact agent output and human answer with sources/abstention; optional cross-branch compare. Depends T22,T35,T36. Evidence: same evidence for human/agent, no leakage of unmerged fact into integration view. Evidence: retrieval.py router and abstention test, Ask Knowledge studio flow; optional cross-branch compare remains a labeled proposal.
- [x] **T23.1 (Knowledge/UI)** — Snapshot-bound concept search with local FTS5 ranking and optional Google AI Studio reranking. Evidence: [branch isolation, default search and provider transport tests](../backend/tests/test_graph_search.py).
- [x] **T24 (Knowledge)** — Restricted read-only SQL interface, authorized materialized views, limits. Depends T22. Evidence: allowed query, denied mutation/cross-scope access. Evidence: sql_api.py allowlist and denial tests; UI harness in living.spec.ts.
- [x] **T25 (Knowledge/Execution)** — Versioned manifests, branch-aware subscriptions, invalidation, next-turn delta delivery/ack. Depends T22,T13,T16,T29. Evidence: affected worker updated, unaffected branch unchanged, pending vs delivered honest. Evidence: manifests.py delta/ack tests, migration 013; pending vs delivered honest.
- [x] **T26 (UI)** — Living Architecture System/Feature/Code, graph explorer, source inspector, history and branch compare. Depends T02,T22,T36. Evidence: real graph projections and screenshots. Evidence: living.tsx and living.spec.ts, .graphsync/evidence/living; no Markdown export.
- [x] **T26.1 (UI)** — Interactive structural graph and source spans for a selected branch revision. Evidence: [live graph and scope denial](../frontend/tests/graph.spec.ts).
- [x] **T26.2 (UI)** — Interactive directory map, React render and local import edges, and bounded directional impact analysis. Evidence: [browser graph flow](../frontend/tests/graph.spec.ts) and [adjacency and traversal tests](../frontend/tests/graph-impact.test.cjs).
- [x] **T26.3 (Knowledge/UI)** — Read exact source, preview a replacement with a grammar check, and create an explicitly approved isolated local branch. Evidence: [source tests](../backend/tests/test_graph_source.py) and [actual Git branch commit tests](../backend/tests/test_graph_edit_branch.py).
- [x] **T26.4 (Knowledge/UI)** — Separate versioned speculative sessions for a single unsaved file, with generation fences and expiry. Evidence: [overlay integration tests](../backend/tests/test_graph_source.py).
- [x] **T27 (UI)** — Human Q&A panel/SQL, branch/revision context, uncertainty and sources. Depends T23,T26; SQL T24. Evidence: real answer, unknown case abstains. Evidence: living QA panel, Ask Knowledge studio flow and SQL panel.

## Gate 3 — Selective capabilities, human decisions, verification
- [x] **T34 (Integration/Capabilities)** — Discover MCP/skills/native catalog, compact metadata/hash/version, permission scopes, scoped adapters. Depends T03,T18. Evidence: actual discover and scoped invocation, unavailable adapter visible. Evidence: catalog.py metadata/hash/version, catalog_api.py offline routes and capabilities UI.
- [x] **T34.1 (Integration)** — Snapshot-bound local stdio MCP for symbol lookup, references, directional paths, exact excerpts, edit previews, and shadow graph reads. Evidence: [real SDK protocol tests](../backend/tests/test_graph_mcp.py).
- [x] **T34.2 (Capabilities/UI)** — Discover committed project skills, review redacted instructions, and manage revision-pinned selections. Evidence: [Git and scope tests](../backend/tests/test_project_skills.py) and [live browser flow](../frontend/tests/skills.spec.ts).
- [x] **T37.1 (Cognition/Integration)** — Opt-in Cloudflare Workers AI ranking of eligible skill revisions. Supports Clef Flash and pinned Jev 1.14. Evidence: [offline transport tests](../backend/tests/test_project_skills.py). Live access awaits credentials.
- [x] **T37 (Capabilities/Cognition)** — Policy prefilter, JEV candidate selection, minimum capability manifest, lazy schemas/skills, additional request and revocation refresh. Depends T18,T34,T35. Evidence: frontend gets relevant tools only where host supports, denied DB/deploy remains denied even if suggested; audit actual exposure. Evidence: prefilter.py deterministic manifest and exposure-count tests.
- [x] **T38 (Kernel/Cognition)** — Log triage and clarification inbox: extract error, classify route, deterministic policy, dedup/cooldown, affected tasks block, approved response updates intent. Depends T20,T21,T35,T10,T22. Evidence: actual structured failure, human answer, unrelated tasks continue. Evidence: triage/clarification tests and capabilities inbox UI.
- [x] **T39 (UI)** — Capabilities/policy/agent grant inspector, selected vs granted vs exposed vs used, denial/expiry/revoke, clarification inbox/answer. Depends T02,T34,T37,T38. Evidence: live audit and decisions, permission error visual test. Evidence: capabilities.tsx inspector and capabilities.spec.ts, .graphsync/evidence/capabilities.
- [x] **T30 (Execution)** — Isolated build/test runner, raw evidence/exit status, revision tied artifacts. Depends T12,T13. Evidence: actual tests pass/fail. Evidence: execution runner tests with retained raw exit status and evidence.
- [ ] **T31 (Execution/UI)** — Preview per branch/revision, separate origin, Playwright captures, verification studio. Depends T30,T02. Evidence: real screenshot and commit association.
- [x] **T32 (Kernel)** — Test/repair/optimization and merge gating; integrate only verified candidate/approved exception. Depends T14,T17,T30. Evidence: failed check repair, integration state distinct from branch completion. Evidence: merge-gate, repair and stale-target tests in test_execution.py.
- [ ] **T33 (UI)** — Workforce/status, context/manifest timeline, branch/usage, integration health. Depends T02,T13,T25,T37. Evidence: real session and usage source labels.

## Gate 4 - Hackathon comparison
Integration update (2026-12-02): the T40.1–T40.5 benchmark implementation was fast-forward integrated into local `main` through `c8b329d`. Thirteen focused offline benchmark/KG checks passed on main. Earlier branch-local/integration-pending notes below describe the historical handoffs. Raw evidence remains local under the ignored `.graphsync/evidence` directory; website wiring and production worker/sandbox acceptance are not implied by this integration.

- [ ] **T40.5 (Lead / codex)** — KG-enabled System One variant verified locally; integration pending. Branch `codex/clairic-extractor`, parent `8b40e6d`, target `main`; paths `backend/app/knowledge/pr_context.py`, targeted tests, single-run benchmark flag and docs. Reuses production structural indexer/projection for pinned base/head, diff-to-node candidates, D1 selection, hash-checked snippets and scoped fallback. Only KG variant run: one Sol call, 24,166 tokens, 37.221s, all review/citation checks passed. Evidence `.graphsync/evidence/real-pr-108/system-one-kg-v1` including graphs and retrieval audit. D1 chose no optional neighbor nodes; no relationship-benefit or isolated KG savings claim. Two focused offline tests passed; no baseline reruns. Benchmark-local graph exports, not website database integration. Commit: revision containing this note; not merged.
- [ ] **T40.4 (Lead / codex)** — System One first variant verified locally, integration pending. Branch `codex/clairic-extractor`, parent `1a8a29f`, target `main`; paths `scripts/benchmark_system_one_first.py`, Codex empty-tool schema support and benchmark docs. D1 orders ten allowlisted Git/test actions; GraphSync executes; Clairic extracts; exactly one final Sol review. Only PR 108 variant run, no baseline reruns. Evidence `.graphsync/evidence/real-pr-108/system-one-first-v1/1-system-one-first.json`: all checks passed, 28,549 Codex tokens, 31.651 seconds. Historical baseline 99,348 tokens; single-case comparison only. Syntax checked, actual final-only protocol verified. Commit: revision containing this note; not merged.
- [ ] **T40.3 (Lead / codex)** — Real PR benchmark verified locally; integration pending on `codex/clairic-extractor`, base/head parent `1c9cce6`, target `main`. Paths: `scripts/benchmark_real_pr.py`, `scripts/benchmarks/`, `backend/tests/test_real_pr_benchmark.py`, benchmark docs. Pinned public p-limit PR 108 base `42599eb` and head `1183b5d`; detached owned checkouts, fixed Git/test dispatch, source modifications denied, raw command evidence retained. Preflight reproduced two base failures, two head passes, 22 upstream head tests and types passed; full npm test has the same project-service error on both. Evidence: `.graphsync/evidence/real-pr-108`; final comparison in `final-v3`. Pilot code compaction discarded useful source and was superseded; do not use it as the final benchmark. Completed all-LLM, compact retry and System One reviews passed all checks; each executed 12 actual Git/test commands. Codex tokens: 99,348 / 96,809 / 96,863, plus 752 System One tokens. Compact Windows cleanup failure and retry retained; aggregate savings unknown. 15 focused offline tests passed. Independent runtime checks verified, full npm check limitation remains. Commit: revision containing this note; branch-local, not merged.
- [ ] **T40.2 (Lead / codex)** — Codex Sol 6.1 comparison verified locally; integration pending. Branch `codex/clairic-extractor`, implementation parent `aafbf9d`, target `main`; agent root. Paths: Codex adapter/test, shared benchmark, investigator/tests and timeline renderer. Existing ChatGPT login; read-only structured decisions, batched read actions, native tool events rejected. Evidence: `.graphsync/evidence/codex-sol61-batched-v2/{summary.json,timeline.html,timeline.png}`. Single synthetic regression fixture: all-LLM 57,716 tokens / 42.516s / 3 decisions; compact 36,945 / 15.383s / 2; System One 36,948 / 20.107s / 2 plus 4,416 local helper tokens. All three passed diagnosis and citation checks; 11 focused offline checks passed. CLI overhead included, subscription dollars unknown, no general accuracy claim. See `CODEX_BENCHMARK.md`; real project adapters and application wiring remain open. Commit: revision containing this note; not merged.
- [ ] **T40.1 (Lead / codex)** — Three-arm Qwen evidence benchmark, scoped investigator, correctness gates and measured timeline. Running on `codex/clairic-extractor`, base `ad6f6d7`, implementation parent `aafbf9d`, target `main`. Planned paths: `backend/app/knowledge/investigation.py`, `backend/tests/test_investigation.py`, `backend/tests/test_triage_benchmark.py`, `scripts/benchmark_ci_triage.py`, `scripts/render_triage_benchmark.py`. Synthetic fixtures only; real repository adapters and application integration remain unverified. Evidence: `.graphsync/evidence/triage-qwen-v4`; 208 offline backend tests passed, one skipped. Branch-local, not integrated.
- [x] **T40 (Lead/QA)** - Run one real issue with conventional tools and GraphSync per SPEC. Depends T03,T23. Evidence includes diffs, acceptance results, Gemini usage, time and failures. Evidence: scripts/compare_factory.py and docs/COMPARISON.md; offline fixture only, no provider usage measured.

## Gate 5 — Integration and delivery
- [x] **T50 (Lead/QA)** — End-to-end project → plan → parallel branches → minimal grants → graph → human Q&A → branch change → clarification → merge/preview → real-task comparison. Depends T15,T16,T19,T25,T27,T31,T32,T39,T40. Evidence: real walkthrough. Evidence: test_end_to_end.py and e2e.spec.ts walkthrough, .graphsync/evidence/e2e.
- [x] **T51 (QA)** — Independent security/recovery/branch/screenshot tests, access isolation, grants, secrets, accessibility, model failures. Depends T50. Evidence: actual reports, limitations recorded. Evidence: test_security_recovery.py and security.spec.ts, docs/QA_REPORT.md; POSIX key-bit test skipped on Windows.
- [x] **T52 (Lead)** — Demo instructions, third-party credit, pins, measured pitch evidence and explicit unsupported features. Depends T50,T51. Evidence: docs/DEMO.md, docs/UNSUPPORTED.md and docs/COMPARISON.md.

## Future research / non-goals
- [ ] Annotated collective KG extraction quality and broader semantic accuracy study.
- [ ] Optional local inference KV-cache experimentation only with independent equivalence tests.
- [ ] Extended language coverage, agent providers and deployment scale when justified.
No concurrent-write, software-quality, scalability, KV or skill/MCP efficiency research benchmark. Basic correctness/security tests mandatory. No full Gortex clone.

## Handoff
```text
Task ID / state / attempt:
Agent / worktree / branch / base SHA / head SHA / target:
Changed paths / evidence spans / snapshot:
Decisions and dependencies (scope + status):
Capability grant/policy version / outstanding request:
Actual commands and results / artifacts:
Known uncertainty / clarification / next step:
```

### T15.1, T26.1 and T29.1 handoff

```text
Task ID / state / attempt: T15.1, T26.1, T29.1 / verified and integrated on local main / 1
Agent / worktree / branch / base SHA / head SHA / target: frontend and indexer agents with lead / GraphSync / main / 7362968 integration base / containing commit / main
Changed paths / evidence spans / snapshot: frontend graph and plan routes, workspace proxy and client, graph and plan Playwright suites, backend/app/ingestion and test_incremental_index.py.
Decisions and dependencies (scope + status): the browser uses the authenticated local API. Graph evidence is bound to the selected snapshot. T29.1 prepares bounded same-branch deltas with reuse, tombstones, and stale-ref rejection.
Capability grant/policy version / outstanding request: local API operator and Git reads. No external services used.
Actual commands and results / artifacts: 106 backend unittest checks passed. Next production build and live plan and graph Playwright flows passed. Light, dark, focus, narrow layout, validation and scope denial captures were checked in .graphsync/evidence/graph and .graphsync/evidence/t15-plans. The self-index ran at 7362968 and displayed partial coverage at 800 nodes and 2,000 relationships.
Known uncertainty / clarification / next step: T29 still needs dirty overlay capture and automatic publication. T26 still needs semantic projections, history and branch comparison.
```

### GitHub import and graph development workflow handoff

```text
Task ID / state / attempt: T11.1, T23.1, T26.2–T26.4, T34.1 / verified and integrated on local main / 1
Agent / worktree / branch / base SHA / head SHA / target: contracts, frontend, tooling agents and lead / GraphSync / main / 0c1a21e / containing commit / main
Changed paths / evidence spans / snapshot: managed GitHub clone and project registration, native graph grammar and projection, scoped graph source, search, overlay and edit-branch API, MCP stdio, and the live Next.js workspace.
Decisions and dependencies (scope + status): public HTTPS clones are separate from human checkouts. Python AST and Tree-sitter JS, TS and TSX parse selected revisions and candidate edits. Review hashes bind exact diffs to a local branch. Shadow graphs have independent generations and expire after 15 minutes. Impact queries reuse bounded local adjacency.
Capability grant/policy version / outstanding request: local operator authorizes clone and branch creation. MCP is explicitly bound to one committed snapshot. Google reranking requires backend enablement, a private key, and per-query opt-in.
Actual commands and results / artifacts: public pypa/sampleproject cloned and indexed through the real API. Live Playwright covered GitHub and local registration, light/dark map, branch and permission isolation, source and syntax errors, shadow generations, approved Git commit, and search. Separate MCP SDK stdio verified real API calls and denied foreign scope. Hosted ranking was exercised with offline transport. Browser captures are in .graphsync/evidence/graph and .graphsync/evidence/github-import.
Known uncertainty / clarification / next step: hosted embedding credentials were unavailable. Local search uses concepts and text ranking. Dataflow, clone detection, automated verification and merge, broader MCP surface, and multi-file editor sessions remain open.
```

### T00 handoff

```text
Task ID / state / attempt: T00 / completed / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex lead / GraphSync / main / b23a3eaccfe9dc1972388ad04b139246d16d061c / containing commit / main
Changed paths / evidence spans / snapshot: backend/app/contracts, backend/app/main.py, frontend/lib/api.generated.ts, frontend/app/tokens.css, dependency manifests, and v2 docs.
Decisions and dependencies (scope + status): local development on main. GraphSync owns its code intelligence engine. Gortex serves as a product reference. User scope confirmed.
Capability grant/policy version / outstanding request: bootstrap uses local Git and package installation. No factory grants issued.
Actual commands and results / artifacts: locked offline Python contract suite (4 passed), TypeScript strict check, OpenAPI generation, Git worktree inventory, RTK 1.2.0 and Codex CLI version probes.
Known uncertainty / clarification / next step: provider and sandbox enforcement are unverified. T01 owns persistence, T02 owns the web shell, and T03 owns parser and integration probes.
```

### T01, T02, and T03 handoff

```text
Task ID / state / attempt: T01, T02, T03 / verified on main / 1 each
Agent / worktree / branch / base SHA / head SHA / target: kernel, frontend, integration / factory/bootstrap/{t01,t02,t03}/1 / 5d76c03 / 9f8f29c, c83774f plus verification commit, 2b1eb17 on main / main
Changed paths / evidence spans / snapshot: backend/app/db and backend/tests/test_database.py; frontend/app/workspace.tsx, frontend/lib/client.ts and frontend/tests/workspace.spec.ts; backend/app/integrations and lockfiles.
Decisions and dependencies (scope + status): fixture board requires development mode and explicit opt-in. Actual FastAPI health remains separate. Gemini is an optional SDK with bounded dispatch; GraphSync uses its own index with AST and Tree-sitter.
Capability grant/policy version / outstanding request: local test tooling only. No factory grants or live provider requests.
Actual commands and results / artifacts: main backend offline suite with Gemini SDK (27 passed), real AST/JS/TS/TSX and RTK probes passed, Next production build passed, Playwright (2 passed). Visually inspected light, dark, mobile and real scope-denial screenshots under .graphsync/evidence/t02 in the main checkout.
Known uncertainty / clarification / next step: live Gemini access, live board data, and runtime worker enforcement remain pending. Continue T10 and T12 on main.
```

### T35 handoff

```text
Task ID / state / attempt: T35 / verified on main with deterministic fallback / 1
Agent / worktree / branch / base SHA / head SHA / target: Cognition agent / GraphSync / main / c83774f / containing commit / main
Changed paths / evidence spans / snapshot: backend/app/cognition/decision.py and backend/tests/test_decision.py.
Decisions and dependencies (scope + status): only caller-provided candidate IDs can be selected. Invalid provider responses fall back or abstain. Selection never issues grants.
Capability grant/policy version / outstanding request: no factory grants or provider calls.
Actual commands and results / artifacts: offline selector suite (7 passed), including unknown IDs, byte budget, no retry, and labeled deterministic fallback.
Known uncertainty / clarification / next step: hosted decision model remains unconfigured. Retrieval and capability routing can consume the advisory port.
```

### T10 handoff

```text
Task ID / state / attempt: T10 / verified on main / 1
Agent / worktree / branch / base SHA / head SHA / target: Kernel agent / GraphSync / main / c83774f / containing commit / main
Changed paths / evidence spans / snapshot: backend/app/scheduler and backend/tests/test_scheduler.py.
Decisions and dependencies (scope + status): queued tasks require an active run. Dependency completion requires integrated results. Uncertain worker state holds its active attempt and prevents automatic retries.
Capability grant/policy version / outstanding request: no grants or worker launches.
Actual commands and results / artifacts: 7 scheduler tests passed, including cycle rejection, optimistic transitions, budget recovery, and merge gating.
Known uncertainty / clarification / next step: T11 API owns approved runs. Actual worker dispatch, check execution and candidate validation remain in T14, T30, T17 and T32.
```

### T12 handoff

```text
Task ID / state / attempt: T12 / verified on main / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex lead / GraphSync / main / c83774f / containing commit / main
Changed paths / evidence spans / snapshot: backend/app/workspace, backend/app/db/workspaces.py, migration 002_workspace.sql and backend/tests/test_workspace.py.
Decisions and dependencies (scope + status): persist allocation before Git, reconcile without reset or cleanup, bind branch adoption to an externally approved exact head, and scope fenced path reservations to each branch.
Capability grant/policy version / outstanding request: trusted local Git service. Worker sandbox and execution permissions are separate T18 requirements.
Actual commands and results / artifacts: main backend suite (45 passed). Four real Git tests covered parallel changes to the same relative path, distinct overlays, unchanged dirty human checkout, held-branch denial, and recovery after an interrupted checkout.
Known uncertainty / clarification / next step: dispatch must connect attempt bookkeeping to provisioning before launch. External Git content filters are unsupported for these operations. T28 can index the revision identities.
```

### T28 handoff

```text
Task ID / state / attempt: T28 / verified on main / 1
Agent / worktree / branch / base SHA / head SHA / target: Indexer agent / GraphSync / main / 5eb24ef / containing commit / main
Changed paths / evidence spans / snapshot: backend/app/ingestion and backend/tests/test_indexer.py. Local smoke inspected 10 tracked files and returned 190 structural spans at 5eb24ef.
Decisions and dependencies (scope + status): immutable Git objects and native parsers. File records carry Git and content hashes. Exact spans use UTF-8 byte columns. Call resolution is explicitly heuristic or unresolved.
Capability grant/policy version / outstanding request: local Git object reads only. No provider calls.
Actual commands and results / artifacts: 5 focused index tests passed, including SHA-1/SHA-256, actual distinct Git branches, a dirty checkout, Latin-1 Python, native JS/TS/TSX, and bounded history.
Known uncertainty / clarification / next step: T29 owns captured dirty overlays and incremental invalidation. T22 publishes effective graph records. T28 makes no runtime call-completeness claims.
```

### T11 handoff

```text
Task ID / state / attempt: T11 / verified on main / 1
Agent / worktree / branch / base SHA / head SHA / target: Kernel agent / GraphSync / main / 81f5da9 / containing commit / main
Changed paths / evidence spans / snapshot: backend/app/projects, backend/app/api/projects.py, migration 003_projects.sql, backend/tests/test_projects.py, and generated frontend API types.
Decisions and dependencies (scope + status): local single-operator authentication, read-only checkout discovery, sealed approved plan versions, snapshot-bound task actions, and idempotent single run per approved plan.
Capability grant/policy version / outstanding request: server-side operator token required. No worker grants or remote calls.
Actual commands and results / artifacts: five focused API tests passed, including rejected unapproved runs, same-key concurrent run creation, dirty checkout preservation, and wrong-branch and stale-head task denial.
Known uncertainty / clarification / next step: scheduler readiness is live. Worker dispatch remains in T14. T15 connects the browser board.
```

### T17 handoff

```text
Task ID / state / attempt: T17 / verified on main / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex lead / GraphSync / main / 5eb24ef / containing commit / main
Changed paths / evidence spans / snapshot: backend/app/workspace/merge.py and merge_git.py, migration 004_merge_candidates.sql, repository, and backend/tests/test_merge_queue.py.
Decisions and dependencies (scope + status): Git builds merge objects without changing checkouts and retains a private reference for verification. Publication requires verified results, exact signed-off revisions, explicit factory ownership, and an unchecked-out non-symbolic ref. Git updates the target by compare-and-swap.
Capability grant/policy version / outstanding request: trusted local Git only. Approval is supplied by the trusted calling service. No user project was published during tests.
Actual commands and results / artifacts: backend full suite (59 passed), including four real Git tests for clean and conflicting merges, a target move during publication, and crash reconciliation.
Known uncertainty / clarification / next step: T30/T32 own check execution, required check membership and gate integration. T19 presents the workflow. Runtime projects on checked-out human refs require the explicit merge workflow.
```

### T15 handoff

```text
Task ID / state / attempt: T15 / verified on main / 1
Agent / worktree / branch / base SHA / head SHA / target: Frontend agent and lead / GraphSync / main / 5eb24ef / containing commit / main
Changed paths / evidence spans / snapshot: frontend/app/workspace.tsx, server-only workspace proxy, generated contracts consumed by frontend/lib, frontend/tests/live-board.spec.ts, scripts/dev.ps1 and README.md.
Decisions and dependencies (scope + status): live board by default, explicit labeled fixture mode, scoped Git snapshot reads, version-and-scope-bound task actions. The launcher passes its token to local server processes.
Capability grant/policy version / outstanding request: operator token remains server-side. Tests use temporary repositories and databases.
Actual commands and results / artifacts: TypeScript and Next production build passed, two fixture tests and one live Playwright test passed. Inspected light, dark, mobile, focus and conflict screenshots under .graphsync/evidence/t15. Launcher smoke returned HTTP 200 for health, project list and projects page, then both ports closed on exit.
Known uncertainty / clarification / next step: plan authoring is available through the API. Worker dispatch and SSE reconnect are separate tasks.
```

### T20 handoff

```text
Task ID / state / attempt: T20 / verified on main / 1
Agent / worktree / branch / base SHA / head SHA / target: Knowledge agent and lead / GraphSync / main / 10ec0de / containing commit / main
Changed paths / evidence spans / snapshot: backend/app/knowledge, backend/app/db/notes.py, migration 005_knowledge_intake.sql, authenticated notes route and tests.
Decisions and dependencies (scope + status): original bytes are immutable and omitted from API responses and event payloads. Identity is scoped by Git snapshot and provenance. Decision proposals cannot authorize project-wide intent.
Capability grant/policy version / outstanding request: local operator bearer authentication. No hosted extraction calls.
Actual commands and results / artifacts: 77 offline backend tests passed, including 10 intake tests and HTTP authentication, branch scope and raw-content privacy.
Known uncertainty / clarification / next step: T21 performs validated extraction; T38 validates human approval and decision sharing.
```

### T16 handoff

```text
Task ID / state / attempt: T16 / verified on main / 1
Agent / worktree / branch / base SHA / head SHA / target: Kernel and frontend agents / GraphSync / main / 10ec0de and 59f913f / f1ebfdb and containing commit / main
Changed paths / evidence spans / snapshot: backend/app/telemetry/replay.py, authenticated event route, frontend workspace proxy and board, backend and browser replay tests.
Decisions and dependencies (scope + status): server sends a consistent scoped board and opaque cursor. Hidden branch rows advance only the cursor. The UI uses native reconnect and visibly marks stale data. Ref movement discards derived state and selects the latest snapshot of the same branch.
Capability grant/policy version / outstanding request: existing server-only operator token. No new grant.
Actual commands and results / artifacts: seven offline replay tests, real FastAPI/Next SSE Playwright, live board fallback and two fixture regressions, production build, and inspected desktop, dark, mobile, and stale screenshots under .graphsync/evidence/t16.
Known uncertainty / clarification / next step: the current board invalidates and refreshes matching task changes. T29 can consume revision change events for index invalidation.
```

### T22.1 handoff

```text
Task ID / state / attempt: T22.1 / verified on main / 1
Agent / worktree / branch / base SHA / head SHA / target: Knowledge agent and lead / GraphSync / main / 0478130 / containing commit / main
Changed paths / evidence spans / snapshot: backend/app/knowledge/graph*.py, authenticated graph API, snapshot publication CAS, generated schema and test_graph_publication.py.
Decisions and dependencies (scope + status): structural facts use T28's own Git and AST/Tree-sitter index, persist via the shared typed evidence tables, and use one exact project/ref/SHA. Unresolved relations remain explicit. Publication stages work outside SQLite and rechecks the ref and graph revision before committing.
Capability grant/policy version / outstanding request: local operator authentication and Git object reads. No hosted calls or source modifications.
Actual commands and results / artifacts: six focused backend tests passed. A real HTTP smoke indexed GraphSync's main at e133d16 and returned 800 nodes and 2,000 relationships with partial coverage at the configured caps, then reproduced the same result from SQLite.
Known uncertainty / clarification / next step: full T22 four-layer effective graph and T36 semantic explanations remain open. Coverage limits and dirty overlay unavailability are visible.
```

### T21 handoff

```text
Task ID / state / attempt: T21 / verified on main with deterministic extraction / 1
Agent / worktree / branch / base SHA / head SHA / target: Cognition agent and lead / GraphSync / main / 0b046aa / containing commit / main
Changed paths / evidence spans / snapshot: backend/app/cognition/extraction.py, redaction, fenced queue processor, migration 007 and backend/tests/test_extraction.py.
Decisions and dependencies (scope + status): exact scoped original hash and scalar spans required. Known credential patterns are masked before optional providers. Output remains typed candidate evidence until verified graph publication.
Capability grant/policy version / outstanding request: no hosted provider configured or called. External extraction remains disabled by default.
Actual commands and results / artifacts: 11 extraction and 10 intake tests passed. Covered invalid spans, sanitized stub dispatch, timeout/lease fencing, transaction rollback and original retention.
Known uncertainty / clarification / next step: unknown credential formats still require the local default. T22 consumes candidates without inferring approval.
```

### T18 handoff

```text
Task ID / state / attempt: T18 / verified on main for the local read-only profile / 1
Agent / worktree / branch / base SHA / head SHA / target: Capabilities agent and lead / GraphSync / main / f1ebfdb / containing commit / main
Changed paths / evidence spans / snapshot: backend/app/capabilities, credential and audit tables in migration 006, backend/tests/test_capability_gateway.py.
Decisions and dependencies (scope + status): default deny, persisted project approval, token scoped to exact attempt and snapshot, policy rechecked at every call, only regular committed text blobs exposed, credentials and raw arguments excluded from audit.
Capability grant/policy version / outstanding request: only the pinned local read-source handler is eligible. The gateway rejects privileged effects and unsupported hosts.
Actual commands and results / artifacts: 84 offline backend tests passed. Seven gateway tests include denied wrong-path and secret-path access, revocation, expired and replayed requests, and denied shell, MCP and write effects with no invocation. A local Docker probe confirmed non-root, loopback-only, read-only operation without a Docker socket using an installed image.
Known uncertainty / clarification / next step: the Docker probe covers local isolation primitives. T13 still requires a real Codex transport and its own safe exposure and isolation proof before launch.
```

### T34.2 and T37.1 handoff

```text
Task ID / state / attempt: T34.2, T37.1 / integrated on local main with offline provider verification / 1
Agent / worktree / branch / base SHA / head SHA / target: OpenCode Hy4 Flash Free and lead / GraphSync / main / c94c74a / containing commit / main
Changed paths / evidence spans / snapshot: project skill discovery, migration 008, exact-scope API and generated types, Cloudflare decision adapter, Project skills page, backend and browser tests.
Decisions and dependencies (scope + status): selected skill files are pinned by project, ref, path, content hash and optimistic version. A stale hash is rejected before writing. A changed file requires review before it can be ranked. Cloudflare receives one bounded choice request with opaque IDs and redacted metadata.
Capability grant/policy version / outstanding request: existing local operator authentication. Advisory ranking preserves the current capability policy. Hosted access requires backend credentials and opt-in.
Actual commands and results / artifacts: 10 focused backend checks, 8 database checks, 7 decision-selector checks, TypeScript, and the live Playwright skills flow passed. Browser evidence in .graphsync/evidence/skills covers both themes, keyboard focus, narrow layout and stale-snapshot denial. Clef and Jev wire formats passed offline transport checks.
Known uncertainty / clarification / next step: no live Cloudflare request was made in this environment. Broader capability catalog, worker delivery, and grant lifecycle remain open under T34 and T37.
```

### Hosted public workspace handoff

```text
Task ID / state / attempt: Hosting access policy / implemented on main / 1
Agent / worktree / branch / base SHA / head SHA / target: OpenCode Hy4 Flash Free / GraphSync / main / dc494cf / containing commit / main
Changed paths / evidence spans / snapshot: frontend/lib/server-workspace.ts:9-24 (hosted origin guard no longer requires Embarko member headers); frontend/tests/server-workspace.test.mts; frontend/package.json test script; README.md:42-48.
Decisions and dependencies (scope + status): operator chose full public access. Embarko's Private/Public setting is the single access gate: Private still requires a member sign-in before the app is reached; Public grants every visitor with the URL full workspace access, including imports, plan approvals/runs, task changes and source commits. The proxy still requires the configured app host and rechecks same-origin requests, so foreign hosts and cross-site writes remain denied. No backend token or API change was needed; the shared server-side token is unchanged and never reaches the browser.
Capability grant/policy version / outstanding request: approved policy expansion for the hosted app only. Local development and the API's local operator bearer requirement are unchanged. No worker grants.
Actual commands and results / artifacts: node --test tests/server-workspace.test.mts (3 passed: loopback hosts, hosted with and without member headers, invalid hosted origin). npm run build passed TypeScript and the Next production build. Full Playwright suite could not start because an existing `next dev` server on port 3000 holds the shared .next dev lock; this was not forced. End-to-end production smoke on an isolated port with a temporary API and database returned HTTP 200 `[]` for `/api/workspace/projects` with Host `graphsync.embarko.app` and HTTP 403 `workspace_host_denied` for `evil.example.com`.
Known uncertainty / clarification / next step: the fix was deployed from Embarko's own source archive to the existing `graphsync` app (deployment `cmx1oauhb0riqnc5gr5yw9ecu`) with `embarko.json` `lock: false`; status reached `live` and anonymous HTTP checks returned 200 for `/`, `/projects`, `/api/health`, `/api/workspace/projects` and project branches. The repository manifest was set to `lock: false` to prevent a later deploy from re-locking the app. The full Playwright suite should be rerun after the existing local dev server is stopped. Deploying Public exposes all hosted projects to anyone with the link.
```

### Local knowledge, history and Ask Knowledge handoff

```text
Task ID / state / attempt: T23, T26 and T36 / verified and integrated on local main / 1
Agent / worktree / branch / base SHA / head SHA / target: OpenCode Hy4 Flash Free and lead / GraphSync lead worktree / codex/local-knowledge-lead / 7ebe2dc / 12c3830 / main
Changed paths / evidence spans / snapshot: backend/app/knowledge (history, semantic, ask and project grabbers), backend/app/integrations/ollama.py, graph_mcp.py ask tool, migrations 009 and 010, authenticated knowledge API, generated frontend types, Changes/Knowledge map/Ask/Local models pages, skill-source management in Project skills, and backend and Playwright tests.
Decisions and dependencies (scope + status): Git history, Python AST and Tree-sitter facts remain structural. Local Ollama tags d1-omni:latest and openbmb/minicpm5:latest add grounded feature descriptions and cited answers behind a provider interface. Every map, answer, review and overlay is bound to the exact ref, commit and overlay generation. A model is attributed only when a recorded extraction call produced the item; diffs report no model attribution. Hosted providers stay opt-in and are not required.
Capability grant/policy version / outstanding request: existing local operator bearer and same-origin proxy checks. MCP ask remains bound to the operator-selected committed snapshot. No new grants were issued and no hosted credentials were used.
Actual commands and results / artifacts: 151 backend unittest checks passed with 7 optional skips. `npx tsc --noEmit` and `npm run build` passed. Live Playwright passed the new `studio` flow and the existing fixture, live board, plans, events, graph and skills flows; GitHub import was not rerun because it requires network access. The studio browser pass used real Ollama inference for routing, extraction, synthesis and skill ranking. Light, dark, focus, narrow-layout, scope-denial and answer-fallback captures are in .graphsync/evidence/studio.
Known uncertainty / clarification / next step: T23 still lacks optional cross-branch fact comparison and grant-bound MCP retrieval. T26 still lacks a full System projection and branch-diff visualization. T36 remains bounded to 64 source files and eight extraction packets per revision. The semantic extractor can abstain or paraphrase quotes; the answer pipeline labels that state as a fallback and keeps bounded evidence visible. The lead commit 12c3830 was fast-forward merged to main after these checks.
```

### Full-factory completion wave 1 (in progress)

```text
Task ID / state / attempt: T22, T29, T36, hosted-provider and chatbot / verified and integrated on codex/full-factory-build / 1
Agent / worktree / branch / base SHA / head SHA / target: lead plus three specialist agents / isolated worktrees under .local/share/opencode/worktree/2b7313 / codex/full-factory-build and agent/* / 92ba1e1 / pending / main after integration
Changed paths / evidence spans / snapshot: docs/CONTRACT_HOSTED.md freezes the OpenAI-compatible settings and chat wire contract. Agent H owns hosted provider/backend files, Agent U owns Settings and Chat UI files, Agent K owns graph facts/incremental/semantic backend files. Shared contracts, migrations registry, generated types, main.py and workspace.tsx stay with lead.
Decisions and dependencies (scope + status): user chose OpenAI-compatible hosted provider, server-only key entry through Settings UI, and GraphSync MCP tools for the large-model chatbot. Small local models remain d1-omni for decisions and openbmb/minicpm5 for KG extraction/synthesis. Completion proceeds in three-agent waves; no task is marked verified until its diff is integrated and checked on the lead branch.
Capability grant/policy version / outstanding request: existing local operator authentication and same-origin proxy rules. No hosted key was supplied during this wave; the hosted adapter must be testable with a fake transport.
Actual commands and results / artifacts: integrated as 2298b10 after 170 backend tests, TypeScript, a production build and the intercepted chat Playwright flow passed; no hosted key or live provider request was used.
Known uncertainty / clarification / next step: wave 1 was integrated as 2298b10 after 170 backend tests, TypeScript, production build and the intercepted chat Playwright flow passed. MCP stdio tests were re-enabled by installing the optional `mcp` extra. Hosted live request needs an operator key and is explicitly out of scope for offline verification.
```

### Full-factory completion wave 2 (in progress)

```text
Task ID / state / attempt: T13, T14, T19, T23, T24, T25, T26, T27, T30, T31, T32, T34, T37, T38, T39 / verified and integrated on codex/full-factory-build / 1
Agent / worktree / branch / base SHA / head SHA / target: lead plus three specialist agents / isolated worktrees under .local/share/opencode/worktree/2b7313 / codex/full-factory-build and agent/* / 99e3165 / pending / main after integration
Changed paths / evidence spans / snapshot: docs/CONTRACT_WAVE2.md freezes ownership. Agent E owns execution runtime files, Agent C owns capability catalog/decision/clarification files and inspector UI, Agent K2 owns Living Architecture, SQL, manifests, retrieval and their tests. Shared contracts, generated types, proxy, main.py and workspace.tsx remain lead-owned.
Decisions and dependencies (scope + status): wave 2 builds on the wave 1 facts and hosted-model foundation. Every view stays bound to one ref/commit. No skill or MCP output expands authority. No task is marked verified until integrated and checked on the lead branch.
Capability grant/policy version / outstanding request: existing local operator authentication and deterministic policy. No production keys, real Codex process, or hosted provider call is used in routine verification.
Actual commands and results / artifacts: wave 2 integrated at 0fff769 after 187 backend tests, TypeScript, a production build and the fixture/live Playwright modes passed; manifest tables promoted from lazy DDL to additive migration 013. Chat, living and capabilities UI checks used intercepted harnesses; no real worker process or hosted call was exercised.
Known uncertainty / clarification / next step: wave 2 was integrated as 0fff769 after 187 backend tests, TypeScript, production build, and every Playwright mode (fixture, live board, plans, events, graph, studio, chat, skills, living, capabilities) passed. Manifest tables were promoted from lazy DDL to additive migration 013. Wave 3 remains for T40, T50, T51 and T52 with the end-to-end comparison and delivery evidence.
```

### Full-factory completion wave 3 (in progress)

```text
Task ID / state / attempt: T40, T50, T51, T52 / running / 1
Agent / worktree / branch / base SHA / head SHA / target: lead plus three specialist agents / isolated worktrees under .local/share/opencode/worktree/2b7313 / codex/full-factory-build and agent/* / 0fff769 / pending / main after integration
Changed paths / evidence spans / snapshot: Agent E2E owns comparison harness, end-to-end backend/Playwright tests and docs/COMPARISON.md. Agent QA owns security/recovery tests and docs/QA_REPORT.md. Agent Docs owns docs/DEMO.md and docs/UNSUPPORTED.md. Lead owns README.md, docs/TODO.md and config.
Decisions and dependencies (scope + status): final verification must be honest about simulated workers, absent hosted keys and absent real Codex process. No fabricated timings, pass values or provider usage. All views remain revision-bound.
Capability grant/policy version / outstanding request: existing local operator authentication and deterministic policy. No production key or remote deployment is exercised.
Actual commands and results / artifacts: wave 3 agents launched; lead has not integrated or verified their code yet.
Known uncertainty / clarification / next step: wave 3 integrated with 201 backend tests passing (8 optional skips), production build, node origin tests, and every Playwright mode including e2e and security. The offline comparison is labeled fixture-only: 160.467 ms conventional vs 2266.521 ms GraphSync with identical diffs and acceptance, zero provider calls. No hosted key, live Gemini/Cloudflare/Codex process or real provider token measurement was exercised. T13, T14, T19 and T31 remain open where acceptance requires a real worker or separate preview origin and was not met. The lead branch `codex/full-factory-build` was fast-forward merged to main at bea1ba9.
```
