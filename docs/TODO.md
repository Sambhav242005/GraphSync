# TODO.md — Implementation backlog v2

**T52.3 (Integration)** — Integrate the Codex board with the existing knowledge and execution tools on `main`. The [integration handoff](#desktop-and-knowledge-integration) records the combined checks. Earlier handoffs describe their own revisions.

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
- [ ] **T13.1 (Execution)** — Operator-initiated local model proposal for a ready task, isolated JavaScript or Python check and reviewed branch creation. Depends T11,T18,T26.3.
- [ ] **T13.5 (Execution/UI)** — Automatic dependency setup, project builds, tests and bounded repairs. Claimed on codex/product at f1fa512 targeting main. Scope covers backend agents, board and API types, tests, README and architecture.
- [ ] **T13.6 (Execution/UI)** — Native Codex agent sessions and chat-to-run. Claimed on codex/product at 190bbb9 targeting main. Paths include backend agents, frontend board chat and client, tests, README and architecture.
- [ ] **T13.4 (Execution/UI)** — Codex repository runs, project skill context and conversational board actions. Claimed on codex/product at 4cdff93 targeting main. Scope covers agents, projects API, local evidence records, isolated checks, Git edit service, board, skills, generated client, tests and docs.
- [ ] **T13.3 (Execution/UI)** — Run signed-in account clients from the local board and review checked proposals. Claimed by Codex on codex/product at 67e7a12 targeting main. Scope covers backend agents, projects/API, frontend board, typed client, tests and docs. Depends on T13.2.
- [ ] **T13.2 (Execution/UI)** — Persist a per-task harness choice on the live Kanban board. Dispatch through the selected Ollama, Codex or OpenCode proposal adapter. Depends T13.1,T14.1,T15. Branch-local evidence in handoff.
- [ ] **T14.5 (Execution/QA)** — Schedule two independent tasks together on a managed branch and verify the reviewed changes against successive approved target revisions. Codex on codex/product at 25d185b3e2dff514a5cfbd22bd57f9aefd81f064 targeting main. Planned paths include backend agent, scheduler and merge services, regression tests, frontend worker queue and task review, docs. Depends T14.4,T30.1,T32. Branch-local checks passed. Integration pending.
- [ ] **T14.4 (Execution/QA)** — Exercise the actual API lifespan and scheduler in independent processes, resume interrupted signed-in sessions across a hard restart and close recovery gaps. Codex on codex/product at 525515d9db81bfe860235f6bcf5779f0e5de38e9 targeting main. Planned paths include backend tests, agent scheduling, session checkpoints and docs. Depends T14.3,T25.1,T30.1. Branch-local checks passed. Integration pending.
- [ ] **T14 (Kernel)** — Dispatch ready workers with branch snapshot and minimum policy-safe capability set; restart/cancel reconciliation. Depends T10,T13,T18. Evidence: two real concurrent workers on distinct branches.
- [ ] **T14.1 (Execution)** — Local operator dispatch, bounded repair, durable review, exact branch and candidate checks and approved local integration. Depends T13.1,T10,T17. Branch-local evidence in the handoff below.
- [x] **T15 (UI)** — Live Kanban, branch and run filters, execution and integration state, and versioned task actions. Evidence: [end-to-end live board test](../frontend/tests/live-board.spec.ts).
- [x] **T15.1 (UI)** — Draft, edit, approve, and start a plan in the live workspace. Evidence: [live plan-to-board flow and dependency validation](../frontend/tests/plans.spec.ts).
- [x] **T16 (Kernel/UI)** — Branch-scoped board snapshots, durable SSE replay, reconnect and stale-state recovery. Evidence: [backend replay](../backend/tests/test_event_replay.py) and [native browser reconnect](../frontend/tests/event-stream.spec.ts).
- [ ] **T19.2 (Execution/UI)** — Expose a branch and checkout inventory, revision comparison and merge queue with honest conflict and freshness information. Codex on codex/product at d89541f5ea64aa8d9f62baa21c8d0758e490068c targeting main. Planned paths include backend projects, workspace, db readers, frontend workspace, generated contract, tests and docs. Depends T17,T19.1,T26.5. Branch-local checks passed. Integration pending.
- [ ] **T19 (UI)** — Branch/worktree table, diffs, candidate queue, compare and conflict/approval states. Depends T02,T12,T17. Evidence: real branch change and blocked conflict view.

- [ ] **T19.1 (Execution/UI)** — Local board integration from registration through reviewed merge, including stale and conflict handling. Claimed by Codex on codex/product at bc1783912c4abb4741534d0d3ad59143471e3729 targeting main. Paths include backend projects, agents, workspace, frontend board, API client, tests and docs. Depends T17,T15,T14.1. Branch-local checks passed. See the local delivery handoff. Integration pending.

- [ ] **T13.8 (Execution/UI)** — Use signed-in Codex by default across API and board, retain intentional legacy choices and provision the pinned standalone test runner on demand. Codex on codex/product at dc5b2b8d0ce9efb4c69418cde1ef11d010562ed7 targeting main. Planned paths include backend projects, agents, tests, frontend board and API types, tests, docs. Depends T13.6,T14.5. Branch-local checks passed. Integration pending.
- [ ] **T13.7 (Execution/UI)** — Active Codex cancellation, session usage and tab-scoped conversation recovery. Claimed by Codex on codex/product at cf1fe9c076ae293401299e5b18214254b91f4f90 targeting main. Paths include backend agents, board chat, generated client, tests and docs. Depends T13.6,T37.2. Branch-local checks passed. See the local delivery handoff. Integration pending.

- [ ] **T14.2 (Execution)** — Reconcile local attempts and interrupted publication on startup, pin follow-up work to the verified managed target. Claimed by Codex on codex/product at 5a093648901e51a81aa39117b1cb02ca1b98ffda targeting main. Paths include backend agents, lifespan, tests and docs. Depends T14.1,T19.1,T13.7. Branch-local checks passed. See the local delivery handoff. Integration pending.

- [ ] **T14.3 (Execution/UI)** — Approved run scheduling across branches with two local workers and interrupted native Codex session continuation. Codex on codex/product, base b6437e177ae12dbbdd282f0dbcd371494e3af97c, target main. Planned paths include backend agents, projects API, lifespan, SQLite migration and repositories, frontend board, generated contracts, docs and tests. Depends T14.2 and T13.7. Branch-local checks passed. Integration pending.

## Gate 2 — Own cognitive knowledge engine
- [x] **T20 (Knowledge)** — Revision-anchored note, log and decision proposal intake, immutable originals, deduplication, and a durable extraction queue. Evidence: [intake and recovery tests](../backend/tests/test_knowledge_intake.py) and [HTTP scope test](../backend/tests/test_projects.py).
- [x] **T28 (Indexer)** — GraphSync structural index for Python and JS/TS/TSX with Git history, exact spans, and unresolved and unsupported states. Evidence: [real Git index tests](../backend/tests/test_indexer.py).
- [x] **T29 (Indexer)** — Incremental index from commit/overlay, affected dependencies, deletion/tombstone, stale job discard. Depends T28,T16. Evidence: changed file, rename/delete, ref move, branch merge/revert and no stale snapshot publication. Evidence: incremental.py invalidation tests and stale-generation fences.
- [x] **T29.1 (Indexer)** — Incremental preparation for committed branch revisions. Evidence: [real Git incremental tests](../backend/tests/test_incremental_index.py).
- [x] **T21 (Cognition)** — Fenced extraction worker, exact typed evidence spans, credential masking, deterministic fallback and abstention. Evidence: [offline extraction tests](../backend/tests/test_extraction.py). Hosted extraction remains disabled by default.
- [x] **T22 (Knowledge)** — Four-layer graph storage, fact status/supersession/conflicts, scoped effective snapshot, reverse dependency index. Depends T20,T28,T21. Evidence: old/main/feature values separate, explicit project decision sharing. Evidence: facts.py tests, migration 012, scoped historical view; integrated at 0fff769.
- [x] **T22.1 (Knowledge)** — Publish and read the structural graph for an exact Git revision. Evidence: [real Git and API publication tests](../backend/tests/test_graph_publication.py).
- [x] **T35 (Cognition)** — Bounded advisory selection, health and versioned deterministic fallback. Evidence: [offline selector tests](../backend/tests/test_decision.py). A hosted decision model remains unconfigured.
- [ ] **T22.2 (Knowledge)** — Keep intentional and operational facts attached to immutable evidence, support conflicts, explicit supersession and project-scoped decisions. Codex on codex/product at 7a83d167d74f44584192470e36167389295edc16 targeting main. Planned paths include backend knowledge, scheduler, project and DB repositories, tests, architecture and docs. Depends T20,T21,T22.1,T38.1. Branch-local checks passed. Integration pending.
- [x] **T36 (Knowledge/Cognition)** — Semantic units with source-backed synthesis, System/Feature/Code projections and invalidation. Depends T22,T29,T35. Evidence: readable auth flow, exact source drilldown, stale unit invalidated and regenerated only as needed. Evidence: facts.py semantic units and living architecture views; bounded to 64 files and 8 packets.
- [ ] **T36.1 (Knowledge)** — Derive cited system, feature and code units from the committed index, reuse unchanged inputs and compare branch history. Codex on codex/product at bf503d599b19aec9a419722e6ac6bebbb39f66b8 targeting main. Planned paths include backend ingestion, knowledge, DB migrations, API, frontend generated types, tests and docs. Depends T22.1,T22.2,T29.1,T35. Branch-local checks passed. Integration pending.
- [x] **T23 (Knowledge)** — Hybrid retrieval/graph traversal, routing, compact agent output and human answer with sources/abstention; optional cross-branch compare. Depends T22,T35,T36. Evidence: same evidence for human/agent, no leakage of unmerged fact into integration view. Evidence: retrieval.py router and abstention test, Ask Knowledge studio flow; optional cross-branch compare remains a labeled proposal.
- [x] **T23.1 (Knowledge/UI)** — Snapshot-bound concept search with local FTS5 ranking and optional Google AI Studio reranking. Evidence: [branch isolation, default search and provider transport tests](../backend/tests/test_graph_search.py).
- [ ] **T23.2 (Knowledge/Execution)** — Answer questions from revision-bound intent, checks or inferred changes with references, conflict handling and explicit abstention, using the same graph as workers. Codex on codex/product at 9b4c36426aa4c6739030539173d78d6311849d0a targeting main. Planned paths include backend knowledge, chat, API, generated types, tests, docs. Depends T22.2,T36.1,T25.1,T27.1. Branch-local checks passed. Integration pending.
- [x] **T24 (Knowledge)** — Restricted read-only SQL interface, authorized materialized views, limits. Depends T22. Evidence: allowed query, denied mutation/cross-scope access. Evidence: sql_api.py allowlist and denial tests; UI harness in living.spec.ts.
- [ ] **T24.1 (Knowledge)** — Offer bounded SELECT queries over isolated projections of one committed revision, with authorization and resource limits. Codex on codex/product at 91ef1956abe0a825308149789374d52c23ec3f7d targeting main. Planned paths include backend knowledge, API, tests, frontend generated types, architecture and task log. Depends T22.2,T36.1. Branch-local checks passed. Integration pending.
- [x] **T25 (Knowledge/Execution)** — Versioned manifests, branch-aware subscriptions, invalidation, next-turn delta delivery/ack. Depends T22,T13,T16,T29. Evidence: affected worker updated, unaffected branch unchanged, pending vs delivered honest. Evidence: manifests.py delta/ack tests, migration 013; pending vs delivered honest.
- [ ] **T25.1 (Knowledge/Execution)** — Deliver bounded revision manifests and changes to approved Codex attempts, persist receipts separately from model behavior and fence stale results. Codex on codex/product at 77fd78f823ebe1e033b407cf49e1426d84150101 targeting main. Planned paths include backend agents, knowledge, db migration, tests and docs. Depends T22.2,T36.1,T37.3,T14.3. Branch-local checks passed. Integration pending.
- [x] **T26 (UI)** — Living Architecture System/Feature/Code, graph explorer, source inspector, history and branch compare. Depends T02,T22,T36. Evidence: real graph projections and screenshots. Evidence: living.tsx and living.spec.ts, .graphsync/evidence/living; no Markdown export.
- [x] **T26.1 (UI)** — Interactive structural graph and source spans for a selected branch revision. Evidence: [live graph and scope denial](../frontend/tests/graph.spec.ts).
- [x] **T26.2 (UI)** — Interactive directory map, React render and local import edges, and bounded directional impact analysis. Evidence: [browser graph flow](../frontend/tests/graph.spec.ts) and [adjacency and traversal tests](../frontend/tests/graph-impact.test.cjs).
- [x] **T26.3 (Knowledge/UI)** — Read exact source, preview a replacement with a grammar check, and create an explicitly approved isolated local branch. Evidence: [source tests](../backend/tests/test_graph_source.py) and [actual Git branch commit tests](../backend/tests/test_graph_edit_branch.py).
- [x] **T26.4 (Knowledge/UI)** — Separate versioned speculative sessions for a single unsaved file, with generation fences and expiry. Evidence: [overlay integration tests](../backend/tests/test_graph_source.py).
- [ ] **T26.5 (Knowledge/UI)** — Extend project views with living architecture, source drilldown, scoped comparison and Markdown export. Include decisions, Q&A and SELECT results. Codex on codex/product at 9bb8a19c3701644daf63bc034b8a45f2ce6e2f46 targeting main. Planned paths include backend knowledge comparison, existing frontend workspace and client, live browser tests, docs. Depends T22.2,T23.2,T24.1,T36.1,T26.4. Branch-local checks passed. Integration pending.
- [x] **T27 (UI)** — Human Q&A panel/SQL, branch/revision context, uncertainty and sources. Depends T23,T26; SQL T24. Evidence: real answer, unknown case abstains. Evidence: living QA panel, Ask Knowledge studio flow and SQL panel.

- [ ] **T27.1 (Knowledge/UI)** — Read-only source questions in board chat, scoped retrieval, exact evidence and abstention. Codex on codex/product, base 38e45a09783b99a51eeb7b616a3f234b57e7eabc targeting main. Planned paths include backend agents, graph services, board chat, generated contracts, tests and docs. Depends T23.1,T26.1,T13.6. Branch-local checks passed. Integration pending.

## Gate 3 — Selective capabilities, human decisions, verification
- [x] **T34 (Integration/Capabilities)** — Discover MCP/skills/native catalog, compact metadata/hash/version, permission scopes, scoped adapters. Depends T03,T18. Evidence: actual discover and scoped invocation, unavailable adapter visible. Evidence: catalog.py metadata/hash/version, catalog_api.py offline routes and capabilities UI.
- [x] **T34.1 (Integration)** — Snapshot-bound local stdio MCP for symbol lookup, references, directional paths, exact excerpts, edit previews, and shadow graph reads. Evidence: [real SDK protocol tests](../backend/tests/test_graph_mcp.py).
- [x] **T34.2 (Capabilities/UI)** — Discover committed project skills, review redacted instructions, and manage revision-pinned selections. Evidence: [Git and scope tests](../backend/tests/test_project_skills.py) and [live browser flow](../frontend/tests/skills.spec.ts).
- [x] **T37.1 (Cognition/Integration)** — Opt-in Cloudflare Workers AI ranking of eligible skill revisions. Supports Clef Flash and pinned Jev 1.14. Evidence: [offline transport tests](../backend/tests/test_project_skills.py). Live access awaits credentials.
- [x] **T37 (Capabilities/Cognition)** — Policy prefilter, JEV candidate selection, minimum capability manifest, lazy schemas/skills, additional request and revocation refresh. Depends T18,T34,T35. Evidence: frontend gets relevant tools only where host supports, denied DB/deploy remains denied even if suggested; audit actual exposure. Evidence: prefilter.py deterministic manifest and exposure-count tests.
- [ ] **T37.2 (Cognition/Execution/UI)** — Active System 1 routing for chat, task context, skill/tool choice and repairs. Claimed on codex/product at cb28a3f targeting main. Scope covers backend agents, bounded decision contracts, tests, frontend board, generated client and docs.
- [ ] **T37.3 (Execution/Capabilities)** — Bind native Codex access, policy, selection, exposure, use and revocation to the approved attempt. Codex on codex/product at 5cd52f78c206ad8ce86a5dc745bc72f2518c65d3 targeting main. Planned paths include backend agents, capability and DB services, tests and architecture. Depends T18,T37.2,T14.3. Branch-local checks passed. Integration pending.
- [x] **T38 (Kernel/Cognition)** — Log triage and clarification inbox: extract error, classify route, deterministic policy, dedup/cooldown, affected tasks block, approved response updates intent. Depends T20,T21,T35,T10,T22. Evidence: actual structured failure, human answer, unrelated tasks continue. Evidence: triage/clarification tests and capabilities inbox UI.
- [ ] **T38.1 (Execution/UI)** — One scoped requirements clarification per Codex attempt, answered on the board and resumed in the same session. Codex on codex/product, base 668da49dde442a4bab529e9288f75de780dc32c5 targeting main. Planned paths include backend agents, knowledge intake, scheduler, frontend board, generated contracts, tests and docs. Depends T14.3. Branch-local checks passed. Integration pending.
- [x] **T39 (UI)** — Capabilities/policy/agent grant inspector, selected vs granted vs exposed vs used, denial/expiry/revoke, clarification inbox/answer. Depends T02,T34,T37,T38. Evidence: live audit and decisions, permission error visual test. Evidence: capabilities.tsx inspector and capabilities.spec.ts, .graphsync/evidence/capabilities.
- [ ] **T39.1 (UI/Execution)** — Expose local worker permissions, policy history, scoped audit evidence and revocation through a branch-aware operator page. Codex on codex/product at e680524c6476275896e87e2651342cc220466936 targeting main. Planned paths include backend project API, worker permissions, frontend workspace, client, generated API, browser tests, README and docs. Depends T37.3,T38.1. Branch-local checks passed. Integration pending.
- [ ] **T30.1 (Execution)** — Retain scoped command outcomes and bounded redacted output across repairs, proposals, approved branches and merge candidates, with explicit input and output integrity. Codex on codex/product at 845f198d83410a1989cb3f6167f386bd9f264635 targeting main. Planned paths include backend agents, DB migration and repository, knowledge, project API, generated contracts and tests, docs. Depends T13.5,T19.2,T25.1. Branch-local checks passed. Integration pending.
- [x] **T30 (Execution)** — Isolated build/test runner, raw evidence/exit status, revision tied artifacts. Depends T12,T13. Evidence: actual tests pass/fail. Evidence: execution runner tests with retained raw exit status and evidence.
- [ ] **T31.1 (Execution/UI)** — Run revision checks from the board and capture desktop, tablet and mobile previews of supported web projects on isolated loopback, with scoped artifact and log inspection. Codex on codex/product at 0fb8783b4f8e16760405fff2cfd26e49e081fbdc targeting main. Planned paths include backend agents runner, DB record extensions and project API, frontend verification, proxy, generated types, tests, docs. Depends T19.2,T30.1. Branch-local checks passed. Integration pending.
- [ ] **T31 (Execution/UI)** — Preview per branch/revision, separate origin, Playwright captures, verification studio. Depends T30,T02. Evidence: real screenshot and commit association.
- [ ] **T32.1 (Kernel/Execution/UI)** — Repair a failed verified branch or conflicting integration candidate on the same approved task, with bounded Codex scheduling, operator control and preserved dependency edges. Codex on codex/product at 4c1b2806e288d8fdbb38781626be14597967e3cb targeting main. Planned paths include backend agents, scheduler and tests, frontend board, typed API and Playwright, docs. Depends T14.5,T13.8,T30.1. Branch-local checks passed. Integration pending.
- [x] **T32 (Kernel)** — Test/repair/optimization and merge gating; integrate only verified candidate/approved exception. Depends T14,T17,T30. Evidence: failed check repair, integration state distinct from branch completion. Evidence: merge-gate, repair and stale-target tests in test_execution.py.
- [ ] **T33.1 (Execution/UI)** — Show worker activity, provider usage, routing, skill disclosure and evidence delivery. Add a branch-specific clarification inbox with reviewed answers. Codex on codex/product at ae118c17692ba678a7858f28820ec24e8ecd2730 targeting main. Planned paths include backend agents, API and db readers, frontend workspace, generated contract, interaction and regression tests, docs. Depends T14.3,T25.1,T38.1,T39.1. Branch-local checks passed. Integration pending.
- [ ] **T33 (UI)** — Workforce/status, context/manifest timeline, branch/usage, integration health. Depends T02,T13,T25,T37. Evidence: real session and usage source labels.

## Gate 4 — Integration and delivery
- [ ] **T50.8 (Integration/QA)** — Claimed by Codex on codex/kardoi-session at 98e37cc3c79e65ea16319570461da5488a13b406 targeting main. Isolate Codex host skills, improve cross-session prefix reuse and measure token usage on the same benchmark. Scope covers backend agents, tests, docs and evidence. Depends on T50.7.
- [ ] **T50.9 (Integration/QA)** — Claimed by Codex on codex/kardoi-session at 3adc0dbbddce6abddeed3c3afc2f57c4c60ea819 targeting main. Resume same-task Codex sessions for follow-up repairs after review checks. Scope covers worker, scheduling, review, tests, docs and benchmark evidence. Depends on T50.8.
- [ ] **T50.10 (Integration/QA)** — Claimed by Codex on codex/kardoi-session at 31e3ffcf7b2231807ac972eaebcb879dc3ad134d targeting main. Investigate subsequent-turn cache reuse, reduce repair overhead and verify against standalone. Scope covers backend agents, tests, docs and benchmark evidence. Depends on T50.9.
- [ ] **T50.11 (Integration/QA)** — Claimed by Codex on codex/kardoi-session at 2eebd2009a48a338a7c387621486634a8d5a6339 targeting main. Trace and reduce repair token overhead in backend agents, add focused tests, document and measure on the paired Pygments benchmark. Depends on T50.10.
- [x] **T50.12 (Integration/QA)** — Claimed by Codex on codex/kardoi-session at e5c14f55e4423fe48e0cfae721d41d25264cb04b targeting main. Update README.md, docs/CODEX_BENCHMARK.md and this handoff, verify the results and integrate the user-approved branch.
- [ ] **T50.7 (Integration/QA)** — Claimed by Codex on codex/kardoi-session at abc38b33064f8c1d10c415b49aa42eace7325bf9 targeting main. Reduce repair replay, stabilize Codex context, measure cache usage, improve local intent routing. Scope covers backend agents, focused tests, docs and matched benchmark. Depends on T50.6. Verified locally, main integration pending.
- [ ] **T50.6 (Integration/QA)** — Claimed by Codex on codex/kardoi-session at bd9ddf5eeb911eb0426e2c0224290901146473ff targeting main. Graph-first scoped worker retrieval, incremental indexing and bounded model inputs. Scope includes agents, ingestion, tests, benchmark and docs. Depends on T50.5. Verified locally, main integration pending.
- [ ] **T50.5 (Integration/QA)** — Claimed by Codex on codex/kardoi-session at 4deb44189aeda9efbb3a17d58764b879a40d8bf0 targeting main. Diagnose local routing and remaining context costs. Scope includes agents/routing.py, repository.py, prompt_text.py, project_checks.py, session.py, focused tests and docs. Depends on T50.4. Verified locally, pending main integration.
- [ ] **T50.4 (Integration/QA)** — Claimed by Codex on codex/kardoi-session at 6a922480e5bf1b8a129c43b64720190ba1fc4723 targeting main. Reduce repeat repair input, handle empty repositories and tie test and visual evidence to revision review. Scope includes backend agents, frontend verification, focused tests and docs. Depends on T50.3. Verified on the working branch. Main integration pending.
- [ ] **T50.3 (Integration/QA)** — Claimed by Codex on codex/kardoi-session at e9948ca5bf1b4398c77d7dc4473da6950392d1bb targeting main. Trace the real Kardoi evidence, connect local System 1 to agent routing, surface branch-specific tasks and source evidence. Scope covers routing, compact plain-text Codex prompts, knowledge publication, launcher settings, the project overview, local skill previews, associated API and workspace views, focused tests and documentation. Depends on T37.2 and T50.2. Verified on the working branch. Main integration pending.
- [ ] **T50.2 (Integration/QA)** — Codex on codex/kardoi-session, base 2a5bca028dc0d0b89b85c554d0bee3b9e06301e3 targeting main. Repair truncated previews observed during the live Kardoi run. Scope covers backend/app/agents/preview.cjs, project_checks.py, backend/tests/test_projects.py and this handoff. Verified on this branch. GraphSync main integration pending.
- [ ] **T50.1 (Integration)** — Codex on codex/kardoi-session, base 5c73d82e3568ceb58ad653ea7aaf2e3cdaefef60, targeting main. Pin the operator-selected Codex model and effort for a monitored Kardoi project run. Scope includes backend/app/agents/session.py, repository.py, session tests, docs and .env.example. Use a separate local repository for application work. No remote publication. Verified on this branch. GraphSync main integration pending.
- [ ] **T50 (Lead/QA)** — End-to-end project → plan → parallel branches → minimal grants → graph → human Q&A → branch change → clarification → merge/preview → restart recovery. Depends T15,T16,T19,T25,T27,T31,T32,T39. Evidence: real walkthrough.
- [x] **T51 (QA)** — Independent security/recovery/branch/screenshot tests, access isolation, grants, secrets, accessibility, model failures. Depends T50. Evidence: actual reports, limitations recorded. Evidence: test_security_recovery.py and security.spec.ts, docs/QA_REPORT.md; POSIX key-bit test skipped on Windows.
- [ ] **T52 (Lead)** — Operator instructions, third-party credit, pins, release evidence and explicit unsupported features. Depends T50,T51.

- [ ] **T52.2 (Delivery/QA)** — Prepare and smoke-test a clean local Windows launch package, document supported operation, pins and release evidence from focused checks. Codex on codex/product at ce79957adff677fae5a5b347621bdddea319792d targeting main. Planned paths include Windows launch scripts, frontend standalone build configuration, packaging and runtime smoke checks, docs and ignored release output. Depends T52.1,T32.1,T50,T51. Branch-local checks passed. Integration pending.
- [ ] **T52.1 (Local delivery)** — Terminal-free launch and shutdown of the installed Windows workspace. Claimed by Codex on codex/product at b90077f13b3b666765d60778852c424dc1a6295b targeting main. Paths include Windows launcher scripts, local production startup checks and documentation. Branch-local checks passed. See the local delivery handoff. Integration pending.

## Research history on pinned pull requests

Integration update (2026-12-02): the T40.1–T40.5 benchmark implementation was fast-forward integrated into local `main` through `c8b329d`. Thirteen focused offline benchmark/KG checks passed on main. Earlier branch-local/integration-pending notes below describe the historical handoffs. Raw evidence remains local under the ignored `.graphsync/evidence` directory; website wiring and production worker/sandbox acceptance are not implied by this integration.

- [ ] **T40.5 (Lead / codex)** — KG-enabled System One variant verified locally; integration pending. Branch `codex/clairic-extractor`, parent `8b40e6d`, target `main`; paths `backend/app/knowledge/pr_context.py`, targeted tests, single-run benchmark flag and docs. Reuses production structural indexer/projection for pinned base/head, diff-to-node candidates, D1 selection, hash-checked snippets and scoped fallback. Only KG variant run: one Sol call, 24,166 tokens, 37.221s, all review/citation checks passed. Evidence `.graphsync/evidence/real-pr-108/system-one-kg-v1` including graphs and retrieval audit. D1 chose no optional neighbor nodes; no relationship-benefit or isolated KG savings claim. Two focused offline tests passed; no baseline reruns. Benchmark-local graph exports, not website database integration. Commit: revision containing this note; not merged.
- [ ] **T40.4 (Lead / codex)** — System One first variant verified locally, integration pending. Branch `codex/clairic-extractor`, parent `1a8a29f`, target `main`; paths `scripts/benchmark_system_one_first.py`, Codex empty-tool schema support and benchmark docs. D1 orders ten allowlisted Git/test actions; GraphSync executes; Clairic extracts; exactly one final Sol review. Only PR 108 variant run, no baseline reruns. Evidence `.graphsync/evidence/real-pr-108/system-one-first-v1/1-system-one-first.json`: all checks passed, 28,549 Codex tokens, 31.651 seconds. Historical baseline 99,348 tokens; single-case comparison only. Syntax checked, actual final-only protocol verified. Commit: revision containing this note; not merged.
- [ ] **T40.3 (Lead / codex)** — Real PR benchmark verified locally; integration pending on `codex/clairic-extractor`, base/head parent `1c9cce6`, target `main`. Paths: `scripts/benchmark_real_pr.py`, `scripts/benchmarks/`, `backend/tests/test_real_pr_benchmark.py`, benchmark docs. Pinned public p-limit PR 108 base `42599eb` and head `1183b5d`; detached owned checkouts, fixed Git/test dispatch, source modifications denied, raw command evidence retained. Preflight reproduced two base failures, two head passes, 22 upstream head tests and types passed; full npm test has the same project-service error on both. Evidence: `.graphsync/evidence/real-pr-108`; final comparison in `final-v3`. Pilot code compaction discarded useful source and was superseded; do not use it as the final benchmark. Completed all-LLM, compact retry and System One reviews passed all checks; each executed 12 actual Git/test commands. Codex tokens: 99,348 / 96,809 / 96,863, plus 752 System One tokens. Compact Windows cleanup failure and retry retained; aggregate savings unknown. 15 focused offline tests passed. Independent runtime checks verified, full npm check limitation remains. Commit: revision containing this note; branch-local, not merged.
- [ ] **T40.2 (Lead / codex)** — Codex Sol 6.1 comparison verified locally; integration pending. Branch `codex/clairic-extractor`, implementation parent `aafbf9d`, target `main`; agent root. Paths: Codex adapter/test, shared benchmark, investigator/tests and timeline renderer. Existing ChatGPT login; read-only structured decisions, batched read actions, native tool events rejected. Evidence: `.graphsync/evidence/codex-sol61-batched-v2/{summary.json,timeline.html,timeline.png}`. Single synthetic regression fixture: all-LLM 57,716 tokens / 42.516s / 3 decisions; compact 36,945 / 15.383s / 2; System One 36,948 / 20.107s / 2 plus 4,416 local helper tokens. All three passed diagnosis and citation checks; 11 focused offline checks passed. CLI overhead included, subscription dollars unknown, no general accuracy claim. See `CODEX_BENCHMARK.md`; real project adapters and application wiring remain open. Commit: revision containing this note; not merged.
- [ ] **T40.1 (Lead / codex)** — Three-arm Qwen evidence benchmark, scoped investigator, correctness gates and measured timeline. Running on `codex/clairic-extractor`, base `ad6f6d7`, implementation parent `aafbf9d`, target `main`. Planned paths: `backend/app/knowledge/investigation.py`, `backend/tests/test_investigation.py`, `backend/tests/test_triage_benchmark.py`, `scripts/benchmark_ci_triage.py`, `scripts/render_triage_benchmark.py`. Synthetic fixtures only; real repository adapters and application integration remain unverified. Evidence: `.graphsync/evidence/triage-qwen-v4`; 208 offline backend tests passed, one skipped. Branch-local, not integrated.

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

### T13.1 local proposal review handoff

```text
Task ID / state / attempt: T13.1 / verified on branch, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / 7ebe2dc / d884a6a / main
Changed paths / evidence spans / snapshot: backend/app/agents/__main__.py:28-144, local.py:19-126, tests/test_local_review.py:30-138, README.md:42-56, AGENTS.md and docs. Operator requested release readiness in place of the prior comparison gate. D12 and F18 updated.
Decisions and dependencies (scope + status): T11, T18 and T26.3 foundations. Operator selects one approved definition. Local inference proposes code without tools. The isolated sibling check records an observation on the base snapshot. Only explicit approval publishes the reviewed preview to a separate local branch.
Capability grant/policy version / outstanding request: local operator only, no worker grant or HTTP surface. No merge, deploy or push.
Actual commands and results / artifacts: python -B -m unittest discover -s tests ran 154 with 5 skipped after isolating Git configuration in the new tests. Initial discovery saw five Git fixture errors. After the final Docker CLI config isolation, GRAPHSYNC_LOCAL_REVIEW_SMOKE=1 python -B -m unittest tests.test_local_review -v passed all 7, including real Ollama ministral-3:3b and Docker on disposable Git data. Separate Python threshold fixture failed before and passed after preview 486e99b0e7c1, publication declined. A copy of redaction.py was denied by source safety checks. git diff --cached --check passed.
Known uncertainty / clarification / next step: standalone modules only. The sibling check cannot establish project-wide correctness. No production rollout, autonomous dispatch, scheduler completion, full verification or integration claim. T13, T14, T30 and T32 remain open.
```

### T14.1 local dispatch and release handoff

```text
Task ID / state / attempt: T14.1 / verified on branch, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / 29a8096 / c4a30d0 / main
Changed paths / evidence spans / snapshot: backend/app/agents/dispatch.py:29-214, workflow.py:20-107, release.py:22-197, local.py, __main__.py, db/migrations/009_local_proposals.sql and typed repositories, scheduler/service.py:190-383, workspace/merge.py:123-130, backend/tests/test_local_review.py, README and architecture.
Decisions and dependencies (scope + status): local CLI with two independent tool-free jobs, optional single budgeted repair, process lock and recovery, immutable attempt input/output links. Board reservations and durable reviews precede branch approval. Branch and candidate suites are separate. The candidate association and task transition commit together. A separate interactive operator decision is required for publication to an explicitly owned local integration ref.
Capability grant/policy version / outstanding request: no model grants, no hosted execution, no remote push or deployment. Existing operator and merge policy retained.
Actual commands and results / artifacts: python -B -m unittest discover -s tests ran 161 tests, 7 skipped, 0 failures before the last recovery changes. Subsequent GRAPHSYNC_LOCAL_REVIEW_SMOKE=1 discovery of test_local_review.py passed 16 including real concurrent Ollama jobs, Docker and disposable Git publication. Additional wrong-snapshot and superseded-candidate test plus test_database and test_scheduler passed 16/16. Disposable schema 8 to 9 upgrade twice preserved a project and passed integrity and foreign-key checks. CLI help and git diff --check passed.
Known uncertainty / clarification / next step: automated tests use disposable repositories and test approval callbacks. Interactive UI and production hosting were not exercised. No live cancellation, general Codex host, custom builds, dependency installation or unrestricted repository support. The flat-suite policy is documented in README. The model service may serialize concurrent requests. No integration of this checkout into main. Release acceptance T50-T52 remains open.
```

### T13.2 per-task harness selection handoff

```text
Task ID / state / attempt: T13.2 / branch verified, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / c05ac8a / ddb3b8d / main
Changed paths / evidence spans / snapshot: backend/app/agents/harnesses.py:1-107, container_cli.py:1-83, install_harnesses.py, workflow.py, dispatch.py, release.py, local.py, __main__.py, contracts/domain.py, db/migrations/010_task_harness.sql, projects, scheduler, frontend/app/workspace.tsx:550-668 and workspace.css, typed client and fixtures, tests and documentation.
Decisions and dependencies (scope + status): versioned task selection and run branch pins. Selected CLI handles one proposal request using local Ollama and no tools. Existing tasks default to Ollama. Two real CLIs generated passing replacements in separate attempts and the disposable repository received two reviewed local branches. A fixed OpenCode session title prevents an auxiliary title request consuming the one-call allowance.
Capability grant/policy version / outstanding request: no privileged model grants. No arbitrary browser commands. The host supplies only local inference. No source mounts, cloud account use, remote push, or deployment.
Actual commands and results / artifacts: python -B -m unittest discover -s tests ran 168 (160 passed, 8 skipped). GRAPHSYNC_HARNESS_SMOKE=1 real harness and feature pin tests passed. SQLite 9 to 10 upgrade preserved the existing task and passed integrity checks. npm test, live board Playwright and npm run build passed. Inspected .graphsync/evidence/t15/board-{light,dark,mobile,conflict}.png including focus, branch selection, error state and overflow. Live board tested reload, wrong origin and unknown harness rejection. git diff --cached --check passed.
Known uncertainty / clarification / next step: local Linux x86-64 Docker image and Ollama required for CLI modes. Selection does not launch workers. Full unrestricted agent sessions, hosted credentials and mid-turn grant refresh are outside this change. The local worktree has a separate workspace database. Integration pending.
```

### T13.3 account execution handoff

```text
Task ID / state / attempt: T13.3 / branch-local, OpenCode live completion blocked by quota, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / 67e7a12 / e79079f / main
Changed paths / evidence spans / snapshot: backend/app/agents/board.py:1-119, harnesses.py:1-100, workflow and dispatch, projects API and drafts, frontend/app/workspace.tsx:610-779, plans, proxy, generated client, tests, README and architecture.
Decisions and dependencies (scope + status): use native account clients from the local board. Codex defaults for new plan-editor tasks. Existing choices retained. Task lock, revision, approved plan, isolated test, saved attempt and preview hash guard the review branch. This supersedes T13.2's local CLI bridge.
Capability grant/policy version / outstanding request: user requested account-backed execution. Only the selected bounded task input goes to the signed-in provider. Hosted use denied. No browser credentials, shell arguments, merge, remote push or deployment.
Actual commands and results / artifacts: backend unittest discovery ran 169, skipped 15, zero failures. Separate test_account_clients passed 4 and final unavailable and board_controls rerun passed 2. npm test and npm run build passed. Plans Playwright passed after updating stale card assertions. Live Playwright with GRAPHSYNC_CODEX_SMOKE=1 passed including SSE, reload, checked review and local branch creation in disposable Git. One cleanup failed with Windows EBUSY before closing the page and adding removal retries. Inspected .graphsync/evidence/t15/board-{light,dark,mobile,conflict,review}.png for themes, focus, overflow, stale state and review. Logs in .graphsync/{harness-tests,livepw,plans-test,frontend-tests,build-harness}.log. git diff --cached --check passed. Local projects, API proxy and health returned 200 on port 3052.
Known uncertainty / clarification / next step: live dual-client smoke failed on OpenCode free quota. Login and restriction checks succeeded. HY4 Flash and DeepSeek Flash reported the limit. Successful OpenCode text parsing covered offline. Retry live after quota returns. Requires installed clients, Docker and committed sibling checks. No full autonomous coding session or hosted account support.
```

### T13.4 repository execution and board chat handoff

```text
Task ID / state / attempt: T13.4 / verified for supported local tasks, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / 4cdff93 / 98f2e64 / main
Changed paths / evidence spans / snapshot: backend/app/agents/repository.py:1-332, chat.py:1-94, context.py:1-30, board, dispatch, harnesses, release, local, API, Git edit service, local record contract, frontend/app/board-chat.tsx:1-139, workspace, plans, skills, typed client, tests, README and architecture.
Decisions and dependencies (scope + status): background repository jobs at the approved pin with no required path selection. Bounded inventory, exact edits, syntax checks, discovered offline suites, one correction, review diff and re-verification of approved local branch. Chat proposes actions for human confirmation. Enabled, safe, unchanged project skills are included in Codex context. No new OpenCode execution mode.
Capability grant/policy version / outstanding request: explicit user request for repository-wide Codex execution. Local authenticated endpoints only. Custom policies block repository mode. No model shell, remote push, integration approval or deployment.
Actual commands and results / artifacts: backend unittest discovery ran 176 with 15 skipped, no failures. Final targeted rerun passed 4 including skill payload, invalidation and restored output. Fixed a Windows line-ending assumption. Mixed nested Python and Node Docker checks passed. npm test, plan Playwright, production build, tsc and live Codex board Playwright passed. A synthetic skill codeword was echoed on one live run but omitted on another. Deterministic assertions check delivery independently. Final live run covered task creation, automatic file and test discovery, reload, review, branch verification and restored status. Inspected .graphsync/evidence/t15/chat-{light,dark,mobile,conflict}.png and board-review.png. Logs in .graphsync/{repository-tests,repo-plans-test,repo-frontend-tests,build-repository,livepw}.log. Staged diff check passed. Local projects, health and proxy returned 200 on port 3052.
Known uncertainty / clarification / next step: limits on inventory, turns and edits. No arbitrary dependency setup. Static-only changes stay pending verification. Skill compliance varies. Local workspace was empty. Integration remains separate.
```

### T13.5 project execution handoff

```text
Task ID / state / attempt: T13.5 / supported local projects verified, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / f1fa512 / 02ec9f8 / main
Changed paths / evidence spans / snapshot: backend/app/agents/project_checks.py:1-349, runner.Dockerfile:1-9, repository.py, release.py, dispatch.py, board.py, frontend workspace, chat and generated API client, tests, README and architecture.
Decisions and dependencies (scope + status): discover public npm and Python environments. Build dependency images with validated metadata. Run committed code and candidate edits offline. Allow four repairs within nine turns. Record the command results and compare all input hashes before accepting branch verification.
Capability grant/policy version / outstanding request: user requested automatic setup and execution. Public package downloads only during provisioning. No host mounts, credential forwarding to the build, direct model shell or automatic publication. Review required for a local branch.
Actual commands and results / artifacts: GraphSync at 02ec9f8 passed Python compilation, npm run build, Python unittest discovery and npm test under the isolated runner. Input digest 56a537169b78082bb73b7fddf8996792afd4f243a638a53e718bf46b1b95a7cc. Four runner tests and three repository tests passed. Live repair smoke injected an incorrect edit, real npm test failed and signed-in Codex corrected it. Live Playwright passed with an npm dependency, both project commands, approval and reload. Inspected board-review and chat-{light,mobile,conflict} screenshots under .graphsync/evidence/t15. Initial Docker cache permissions and build output loading, dev server lock and a root manifest test path error were corrected and retested. Logs in .graphsync/{checks-final,checks-unit,repair-smoke,livepw}.log. Staged diff check passed. Local projects, health and proxy returned 200.
Known uncertainty / clarification / next step: private registries, external services, npm workspaces and unsupported build systems require separate configuration. Reviewed tasks remain separate from integration. Docker caches images locally. No deployment or merge.
```

### T13.6 native Codex session handoff

```text
Task ID / state / attempt: T13.6 / verified on local branch, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / 190bbb9 / e8ccc5a / main
Changed paths / evidence spans / snapshot: backend/app/agents/session.py:1-196, repository.py:203-357, harnesses.py, board.py, chat.py:59-107, frontend/app/board-chat.tsx:57-149, workspace.tsx, workspace.css, plans.tsx, client and generated types. Tests in test_codex_session.py, test_local_review.py and live-board.spec.ts. README and architecture updated.
Decisions and dependencies (scope + status): Codex CLI 0.177.4 App Server with ChatGPT. Per-attempt read-only thread and a single approved dynamic read_source tool, structured proposals, Docker checks and evidence-backed review. Chat uses bounded history and separate threads with status and reviewed check summaries. Create and run submits the returned task version after confirmation.
Capability grant/policy version / outstanding request: existing default repository policy. Disabled configured MCP servers by name and checked effective restrictions. No host commands from the model, automatic commit, push, deployment or merge. Custom policies remain blocked. Integration needs lead review.
Actual commands and results / artifacts: isolated run_project at e8ccc5a3b52dbbdf7b1d547bcf3f72c60d7dce53 passed Python compileall, Next production build, unittest discovery and npm test. Input digest f9104f4d0a32c8902b3121ad378123f68ec1539a72bfd93b4bd50580ae5eb8db. Six session tests, 11 skill tests and five targeted chat/repository tests passed. A two-turn live tool probe recalled a synthetic file after one read. GRAPHSYNC_REPAIR_SMOKE=1 deliberately corrupted a real first turn, npm failed and Codex repaired the candidate on the same thread. GRAPHSYNC_TEST_LIVE=1 GRAPHSYNC_CODEX_SMOKE=1 Playwright passed chat, branch isolation, stale actions, permission denial, focus, error recovery, mobile overflow, creation, checks, review, commit and reload. Inspected .graphsync/evidence/t15/chat-{light,dark,mobile,conflict}.png and board-review.png. Initial tool dispatcher denial and a missing retry context regression were fixed and retested. Logs in .graphsync/session-{live,repair,skills,self}.log. Git diff check passed. Local /projects, /api/health, project proxy and backend health returned 200. Zero registered projects.
Known uncertainty / clarification / next step: the native protocol is version-sensitive. Restarting an interrupted attempt requires recovery and retry. Skills are advisory. Existing dependency, language, file, verification and repair limits apply. The local development server is separate from a packaged production deployment. No changes to the user's main checkout.
```

### T37.2 System 1 routing handoff

```text
Task ID / state / attempt: T37.2 / verified locally, awaiting integration / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / cb28a3f / 63551e1 / main
Changed paths / evidence spans / snapshot: backend/app/agents/routing.py:1-164, session.py:123-222, context.py:15-37, chat.py:81-135, repository.py:205-341, board.py, frontend/app/board-chat.tsx:21-41, workspace, generated contracts, tests, README and architecture.
Decisions and dependencies (scope + status): user requested active System 1. Cloudflare credentials unavailable. Local board probes signed-in Codex for a separate low-effort classifier. One tool-free decision per message, work start or repair. Only allowlisted route IDs affect strategy, selected context and tool exposure. Skill bodies are loaded by reviewed hash. Board distinguishes local fallback, model choice and provider-reported token counts.
Capability grant/policy version / outstanding request: no new tools or external grants. Only existing read_source inside the approved repository scope. No automatic task action, harness change, commit or integration. Manual Cloudflare ranking remains separate.
Actual commands and results / artifacts: 8 offline routing and 8 session tests, 11 project skill tests, 5 workflow tests including GRAPHSYNC_REPAIR_SMOKE=1 passed. Live Playwright with GRAPHSYNC_CODEX_SMOKE=1 verified chat creation, gpt-6-luna, skill loading, checked review, approval, reload, branch/version denial, mobile focus and overflow. Inspected .graphsync/evidence/t15/chat-{light,dark,mobile,conflict}.png and board-review.png. Error-state fallback UI used a fixture. Earlier blocked tool activity and missed arithmetic skill prompted stricter isolation and an explicit local matching fallback. A stale dev server lock and a test mock were fixed before rerunning. Isolated run_project at 63551e1 passed Python compilation, npm run build, Python unittest discovery and npm test. Input hash abb5485bb8b7ca161d4f4aa168789a0c328a0cd662ef4e651487428d3f145b1b. Logs in .graphsync/s1-{self,live,skills,repair}.log. Local board, proxy and API health checks returned 200.
Known uncertainty / clarification / next step: the reviewed implementation route reported 5174 provider tokens and 5.43 s for one call. No net savings claim. The classifier uses the Codex account and is separate from optional JEV. Global multi-agent scheduling and arbitrary MCP tools are outside this scoped change. No merge or deployment.
```

### T19.1, T13.7, T14.2 and T52.1 local delivery handoff

```text
Task ID / state / attempt: T19.1, T13.7, T14.2 and T52.1 / verified locally, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / bc1783912c4abb4741534d0d3ad59143471e3729 / 222f9ff51ab68d233fb697fdba45742d0057778f / main
Changed paths / evidence spans / snapshot: cf1fe9c registration, agents/board.py:97-147 and release.py:165-250, frontend/app/workspace.tsx and generated API. 5a09364 agents/control.py, session.py, chat.py, repository.py, board-chat.tsx:35-136 and board controls. b90077f agents/recovery.py, repository.py:351-430 and main.py. 222f9ff Start GraphSync.cmd, Stop GraphSync.cmd, scripts/desktop.py and README. Tests in test_local_review.py, test_codex_session.py, live-board.spec.ts and github-import.spec.ts.
Decisions and dependencies (scope + status): registration can create a dedicated factory/integration target. Exact task and candidate approval required. Later attempts can follow approved publications only on that managed target. Startup reconciles saved proposals or abandoned attempts and previously approved publications without replay. A single local process handles stop requests. A tab restores up to 12 accepted messages for its project and revision, never pending actions. The Windows launcher uses installed dependencies.
Capability grant/policy version / outstanding request: existing default local policy. No extra model tools, hosted worker, main update, remote push or deployment. Merge smoke used disposable Git data. Integration lead review remains outstanding.
Actual commands and results / artifacts: 25 focused offline tests and three restart, stop and follow-up tests passed, with overlap. Initial merge test import needed tests on PYTHONPATH. Live Playwright with GRAPHSYNC_CODEX_SMOKE=1 passed cancellation, chat recovery and isolation, implementation and regression test creation, npm build and tests, review, candidate approval, reload and unchanged human HEAD. GitHub import browser test passed with simulated responses. Fixed ambiguous selectors and stopped an old dev server before reruns. Inspected .graphsync/evidence/t15/merge-{light,dark}.png, worker-stop.png, chat-{mobile,conflict}.png, board-review.png and launch-{first,second}.png. Local production startup, shutdown, duplicate invocation and authenticated proxy passed. Unauthenticated project API returned 401. Logs in .graphsync/{completion-live,completion-github,worker-live,worker-offline,reconcile,completion-self}.log. Docker run_project at b90077f passed compileall, npm run build, unittest discovery and npm test. Input hash 070cb69d911c411743a06b56dcc8e81a90390403ca1486e24aba8f0876de7b7f. Repeated all four successfully at 222f9ff with input hash f3d3c0c0c536e86c953768d59bf28c44c0ed8733734bee007d8e9719da8eb00b in .graphsync/desktop-self.log.
Known uncertainty / clarification / next step: active Docker stages may finish before stop. No resume of an interrupted native model thread. A new checkout requires dependency installation. Existing ordinary targets remain review-only. Arbitrary target movement, parallel dispatch and multi-process recovery require additional handling. Full architecture projections, graph Q&A, clarification, previews, permission inspection, independent release validation and packaging remain open. OpenCode expansion deferred by the user.
```

### T14.3, T27.1 and T38.1 local handoff

```text
Task ID / state / attempt: T14.3, T27.1, T38.1 / checked locally, awaiting integration / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / b6437e177ae12dbbdd282f0dbcd371494e3af97c / cbcf485fe352135718754a4d66ecea318d5d1e4a / main
Changed paths / evidence spans / snapshot: 38e45a0 backend/app/agents/pool.py:69-199, session.py:149-278, repository.py:221-507, scheduler/service.py, db/workers.py and migration 011, main.py and frontend/app/worker-queue.tsx. 668da49 agents/questions.py:38-89, routing.py, chat.py and board-chat.tsx. 12d2133 agents/board.py:155-198, repository.py, scheduler/service.py:229-302, knowledge/intake.py, workspace.tsx:709-850. Generated API, docs, test_codex_session.py, test_local_review.py and live-board.spec.ts including selector correction cbcf485.
Decisions and dependencies (scope + status): Local board approvals cover a reviewed batch of up to 50 tasks for 24 hours. Two slots shared with manual repository runs. Managed target waits for operator decisions and merge. Recovery binds saved native thread and latest turn to the account, task, policy, branch, model and skills. At most two reconnects in 40 minutes. One question per attempt releases capacity, retains the original deadline and records scoped intent atomically with the answer. Source chat uses the committed graph, supplies up to four eligible excerpts and returns citations or an unknown. No board mutations in source mode.
Capability grant/policy version / outstanding request: Default single-process local policy only. No new model tools, host access, custom policy override, automatic merge, push or deployment. Codex keeps repository threads locally. Integration lead review remains pending.
Actual commands and results / artifacts: .graphsync/pool-offline.log (20), qa.log (10) and clar3.log (3) report passing focused tests with overlap. Native probes in resume-probe.log and resume-interrupt.log restored a completed response and continued a deliberately interrupted synthetic turn in the same thread. GRAPHSYNC_POOL_SMOKE=1 unittest parallel worker and ticket tests passed twice including pool-final-live.log. Two distinct signed-in Codex sessions on disposable branches with Docker checks and a simulated disconnect after a real response. Database reopened and pool reconstructed, one attempt per branch, human HEAD unchanged. GRAPHSYNC_CODEX_SMOKE=1 Playwright passed queue and source checks separately in pool-board.log and qa-board.log. Two clarification runs were stopped after an exact label locator lost the populated textarea. Reproduced and corrected using a stable locator with a separate accessible name assertion. Final clar3-board.log passed the complete signed-in browser flow through task creation, clarification, reload, answer, implementation, tests using the requested inputs, reviewed commit and approved local merge. Confirmed the checkout HEAD did not move. Inspected .graphsync/evidence/t15/queue-{dark,light,error}.png, source-{dark,light}.png, question-{dark,light}.png and merge-{dark,light}.png. Browser checks include focus, overflow, branch scope, 401, 403 and stale versions.
Docker run_project passed compileall, npm run build, unittest discover and npm test at 38e45a0 (pool-self.log) and 12d2133 (final-self.log, input 529f7c7a957b67bac7cff3030ea0efabae9507f0cd2e54742ce20a841e41c7d4). All four passed again at cbcf485 with input 421fbc07130a4d88714032eab61dea48a8525e092db4e18d6ff60e1654a85134 in release-self.log. Restarted the empty loopback workspace via Stop GraphSync.cmd and Start GraphSync.cmd. Verified HTTP 200 on Projects, proxy and both health endpoints, HTTP 401 on direct unauthenticated project access, SQLite schema version 11 and quick_check OK.
Known uncertainty / clarification / next step: No resume before an initial checkpoint or across changed inputs. Checks may run again. No distributed worker coordination. Source references establish scope and provenance, model interpretations still require review. Broader semantic and SQL questions, capability inspection and revocation UI, revision previews, independent security and release validation, and self-contained packaging remain open. OpenCode expansion deferred by user.
```

### Native worker permissions and local audit

```text
Task ID / state / attempt: T37.3, T39.1 / verified on product branch, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / 5cd52f78c206ad8ce86a5dc745bc72f2518c65d3 / c8a6f177c2b7eee1e0c5c4a796607bd5d41a7e03 / main
Changed paths / evidence spans / snapshot: e680524 backend/app/agents/access.py, repository.py:221-507, pool.py, board.py, routing.py, chat.py, backend/app/db/capability_audit.py and repositories.py. Operator page, client and route, generated API, backend/app/api/projects.py, frontend/tests/operators.spec.ts, backend/tests/test_local_review.py, README and architecture.
Decisions and dependencies (scope + status): Repository context, extra read requests, dynamic tool and skill exposure share a single native attempt grant. The controller authenticates each turn and read and rotates the in-memory bearer on restart without extending access. Only the revision-bound metadata reaches the operator. Accepted-turn exposure and recorded use are distinct. Project-wide limits invalidate old pending approvals and require resolving open work.
Capability grant/policy version / outstanding request: Local API only, project policy v1 by default. Narrowing and restoring limits within the hard maximum require operator confirmation and expected version. No shell, network or direct MCP grant. No changes to the main checkout.
Actual commands and results / artifacts: New tests first failed without the native service, policy command and endpoint. Corrected a CRLF assertion in the fixture. Offline unittest groups passed with overlap in .graphsync/access-{focused,revoke,expiry}.log. Live parallel signed-in Codex plus Docker passed with restart recovery in access-pool.log. Docker run_project at e680524 passed all four checks, input 034645a2d8a120cf5ed4201392ff9e5ec56b3981582e60ed663c4e7855b0d7b5. Playwright needed a longer initial development compile wait and a scoped alert locator. Browser checks cover origin and auth denials, stale policy, reload, branch filters, revocation, focus and overflow. Inspected .graphsync/evidence/t15/access-{light,dark,error,grant}.png. GRAPHSYNC_TEST_LIVE=operators with signed-in smoke passed twice, including actual exposure before revocation in operators4-live.log. TypeScript passed.
Known uncertainty / clarification / next step: Old checkpoints missing grants require fresh attempts. A step in progress can finish after revocation. Deadlines include clarification time. Existing generic custom policies remain unsupported. Further release evidence below.
```

### T22.2 scoped intent and checks

```text
Task ID / state / attempt: T22.2 / verified on product branch, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / 7a83d167d74f44584192470e36167389295edc16 / bf503d599b19aec9a419722e6ac6bebbb39f66b8 / main
Changed paths / evidence spans / snapshot: backend/app/knowledge/facts.py:52-219, api/graph.py, projects/service.py:253-268, scheduler/service.py:278-285, agents/repository.py:391-417, frontend/lib/api.generated.ts
Decisions and dependencies (scope + status): Approved criteria and answers are intentional inputs. Check results describe the candidate. Visibility defaults to one committed snapshot. Only an explicit operator decision can be shared.
Capability grant/policy version / outstanding request: Existing authenticated API. Proposals and extracted fields confer no permissions.
Actual commands and results / artifacts: backend python -m unittest test_graph_publication test_projects test_knowledge_intake and three worker tests passed 27 in .graphsync/facts-all.log. Separate proposed note regression passed in fact-note.log. OpenAPI client regenerated.
Known uncertainty / clarification / next step: Human decision UI and worker delivery tracked separately. A matching topic with different active texts is disputed, without inferring contradictions between unrelated topics.
```

### T36.1 and T25.1 architecture and receipt handoff

```text
Task ID / state / attempt: T36.1, T25.1 / verified on product branch, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / bf503d599b19aec9a419722e6ac6bebbb39f66b8 / 91ef1956abe0a825308149789374d52c23ec3f7d / main
Changed paths / evidence spans / snapshot: 77fd78f backend/app/knowledge/architecture.py:85-284, ingestion/*_structure.py, db/migrations/012_architecture.sql. 91ef195 agents/manifests.py:24-150, repository.py:293-442, agents/release.py:236-264, db/contexts.py, db/migrations/013_worker_contexts.sql.
Decisions and dependencies (scope + status): Committed static summaries are inferred. The reverse index and graph refresh invalidate removed or changed dependencies. Approved inputs are delivered as bounded changes. Only a provider turn ID proves submission. Resumed results retain their original receipt. Approval checks include the current intent revision.
Capability grant/policy version / outstanding request: Codex repository-context grant. No new browser tool rights. Publication still requires exact operator approval.
Actual commands and results / artifacts: backend unittest suites in .graphsync/sem-all.log (49 passed, optional Gemini SDK skipped), sem-final.log (3), ctx-reg.log (17), ctx-preflight.log (5). context-live-pool.log passed with two signed-in native workers, a dropped response, same-thread recovery and one receipt per confirmed turn. The first preflight exposed a pending turn without an ID. The corrected test passed.
Known uncertainty / clarification / next step: Graph coverage is bounded by published symbols and resolved imports. No runtime inference or claim of model comprehension. Older incompatible checkpoints require retry. Integration with main remains pending.
```

### T24.1 and T23.2 local queries and cited answers

```text
Task ID / state / attempt: T24.1, T23.2 / verified on product branch, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / 91ef1956abe0a825308149789374d52c23ec3f7d / 9bb8a19c3701644daf63bc034b8a45f2ce6e2f46 / main
Changed paths / evidence spans / snapshot: 9b4c364 backend/app/knowledge/queries.py:36-129, app/api/graph.py. 9bb8a19 backend/app/agents/lookup.py:23-117, questions.py:38-95, chat.py, ingestion/*_structure.py and generated API types.
Decisions and dependencies (scope + status): An isolated materialized read model gets a SELECT allowlist and bounded VM. Static questions use local records and no hosted inference. Scoped source questions may use the signed-in account and must cite a supplied excerpt.
Capability grant/policy version / outstanding request: Existing authenticated local operator routes only. Unapproved proposals never reach workers or SQL.
Actual commands and results / artifacts: backend unittest log .graphsync/sql.log covers denials and scope including attachment, mutation, hidden tables, filesystem functions and runaway computation. ask-verified.log passed 16 tests. Self-hosted runner on 9b4c364 completed four steps including both builds and both suites in knowledge-self.log, input 94aec7ff7cc7fa4bbefe0366c3f47f3776a4d39941d3f228a775a5160b1d04ff.
Known uncertainty / clarification / next step: Static summaries do not establish runtime behavior. SQL is intentionally limited to the four projections.
```

### Architecture, decisions and worker handoff

```text
Task ID / state / attempt: T26.5, T33.1 / verified on product branch, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / 9bb8a19c3701644daf63bc034b8a45f2ce6e2f46 / 1b3147aeb53be25eed31dad8120ba0ee2652f34f / main
Changed paths / evidence spans / snapshot: ae118c1 frontend/app/{architecture,evidence,evidence-source}.tsx, backend knowledge comparison and tests. 1b3147a backend/app/agents/workforce.py:43-110, frontend/app/workforce.tsx:18-178 and frontend/tests/workforce.spec.ts:14-100.
Decisions and dependencies (scope + status): The selected Git ref persists within a tab. Worker receipts are limited to the exact snapshot. Questions resume the matching task version and attempt. Codex reported model and thread counts remain separate from System 1 routing usage.
Capability grant/policy version / outstanding request: Local authenticated operator only for worker activity. Answering requires a live grant. Delivery is measured independently of instruction adherence.
Actual commands and results / artifacts: TypeScript noEmit passed. .graphsync/cmp.log, workforce.log, knowledge-ui3.log and workforce-live.log passed. Playwright used temporary local Git repositories, signed-in Codex and isolated checks for the question and resume run. Inspected .graphsync/evidence/t15/{architecture,decisions,knowledge,inbox,workforce}-{light,dark}.png, architecture-comparison.png, knowledge-error.png and workforce-error.png. Tested invalid scope, denied origin, rejected sensitive reply, mobile overflow, keyboard focus, exact evidence, and return to review.
Known uncertainty / clarification / next step: Recent sessions capped at 100 per revision. Historical evidence never grants permission to resume. Approval still required to create a reviewed branch.
```

### Branch overview and repair handoff

```text
Task ID / state / attempt: T19.2 / verified on product branch, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / d89541f5ea64aa8d9f62baa21c8d0758e490068c / 845f198d83410a1989cb3f6167f386bd9f264635 / main
Changed paths / evidence spans / snapshot: backend/app/projects/overview.py:1-239, ingestion/git_source.py, db/merge_candidates.py and API. frontend/app/branches.tsx:1-186, workspace, generated client and tests.
Decisions and dependencies (scope + status): The primary checkout remains read-only. Overlap derives from paths changed on both sides of a single merge base. The queue shows Git-reported conflict and observed target drift separately. Draft repairs are unapproved Codex plans.
Capability grant/policy version / outstanding request: Bounded local diff from committed regular text files only. Full-content sensitive-value check on both sides before release. Linked user worktrees are never scanned implicitly.
Actual commands and results / artifacts: .graphsync/overview.log passed two tests with real Git, mocked preliminary runner for the stale approval test. TypeScript noEmit passed. .graphsync/branches2-ui.log passed real Git conflict, scoped draft, denied origin, restricted diff and dirty checkout. Visually inspected evidence/t15/branches-{light,dark,error}.png. Updated desktop production server, verified projects and health endpoints 200 and direct private API 401 before and after the isolated browser suite.
Known uncertainty / clarification / next step: Shows 100 lanes and 100 candidates per selected ref. Other user checkouts report unknown dirty status. Older Git may show unknown counts beyond the capped fallback.
```

### Command evidence handoff

```text
Task ID / state / attempt: T30.1 / verified on product branch, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / 845f198d83410a1989cb3f6167f386bd9f264635 / 0fb8783b4f8e16760405fff2cfd26e49e081fbdc / main
Changed paths / evidence spans / snapshot: backend/app/agents/{verification.py:1-152,project_checks.py,repository.py,release.py,board.py,local.py}, db/verification.py and migration 014, API, redaction, generated types and tests.
Decisions and dependencies (scope + status): Label proposal, approved branch and candidate checks separately. Only identical project inputs can reuse matching successful proposal records. Failed branch checks trigger the scheduler’s repair stage. Reports are append-only.
Capability grant/policy version / outstanding request: Authenticated local operator and exact project/ref/commit/run required for each log. Hash original output before redaction. Restrict the copy kept on disk to cleaned content with per-command and run limits.
Actual commands and results / artifacts: execution-full.log ran 71 tests, 64 passed and 7 external opt-ins skipped. verification-live.log ran a signed-in Codex session with an injected incorrect first edit, actual Docker npm dependency install, build and tests, repair, same-thread check and identical-input evidence reuse. redaction.log passed 17 tests. Updated local server and verified DB schema 14, quick_check ok, foreign_key_check empty, health 200, unauthenticated verification 401.
Known uncertainty / clarification / next step: Project runner omits the body when the 1 MB transfer budget is exhausted. Persisted logs are limited to 128 KiB per step. Unsupported check setups remain blocked.
```

### Isolated preview and verification studio handoff

```text
Task ID / state / attempt: T31.1 / verified on product branch, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / 0fb8783b4f8e16760405fff2cfd26e49e081fbdc / a0feebd92666c010e262557dffc6c801d220fba2 / main
Changed paths / evidence spans / snapshot: backend/app/agents/{project_checks.py,inspection.py:1-86,preview.cjs:1-90,preview.py:1-109,verification.py}, verification records/API and frontend/app/verification.tsx:1-221, proxy, project links and tests.
Decisions and dependencies (scope + status): An authenticated operator may request a bounded verification for an explicit current revision. Browser origin exists only inside the container. Show each viewport, error counts, comparison and logs. Capture-only results cannot satisfy a test gate.
Capability grant/policy version / outstanding request: Local only. No host mounts or host browser execution of project output. Capture all three frames or withhold the preview. Validate PNG scanlines, drop metadata and block recognized sensitive text. Preserve ProgramFiles solely for Docker CLI plugin discovery.
Actual commands and results / artifacts: pv-live.log passed 13 tests including a real Docker build and Playwright. TypeScript noEmit passed. verification-web2.log passed deliberate failed tests with redaction, build output, a separate static branch, denied artifact, wrong branch, mobile and focus. Inspected .graphsync/evidence/t15/verification-{light,dark,comparison,failed,denied}.png. Updated local build gI4_-pqdgTuxBT1IYZF8a, health and verification page OK, missing scope denied and private API requires authentication.
Known uncertainty / clarification / next step: One unambiguous web root. Supports static index, dist/build/out from supported build scripts and Next production output. Isolated screenshot comparison only. No host-served project code or external data in preview.
```

### Whole-process recovery and verification replay

```text
Task ID / state / attempt: T14.4 / verified on product branch, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / 525515d9db81bfe860235f6bcf5779f0e5de38e9 / 25d185b3e2dff514a5cfbd22bd57f9aefd81f064 / main
Changed paths / evidence spans / snapshot: backend/app/agents/repository.py::_verify_proposal, verification.py::record, db/verification.py, frontend/lib/api.generated.ts, tests/test_restart.py and test_local_review.py, README and architecture.
Decisions and dependencies (scope + status): Save completed proposal checks and private result metadata atomically. Restore them only for the matching returned turn, candidate, attempt and committed snapshot. A failed check retains its diagnostic and counts toward the original repair budget.
Capability grant/policy version / outstanding request: Existing Codex permission, provider identity, live grant, approved intent, task and budget checks still apply. No publication or extra provider privileges.
Actual commands and results / artifacts: python -B -m unittest test_restart and the clarification test with GRAPHSYNC_RESTART_SMOKE=1 passed 5/5 in .graphsync/restart-fixed.log. Two signed-in recovered sessions across separate server processes, one successful verification each, identical original IDs, unchanged checkout. restart-red.log captured duplicate verification before the fix. restart-suite.log had one older stub missing an acknowledged response, corrected and retested. TypeScript noEmit passed. Previous Docker build and both suites passed in pv-self.log. Its isolated preview reports API unavailability as expected.
Known uncertainty / clarification / next step: An interruption before recording the verification transaction can repeat an isolated check. A changed thread or expired permission requires review. Shared-target scheduling is separate work.
```

### Independent workers, ordered managed publication

```text
Task ID / state / attempt: T14.5 / verified on product branch, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / 25d185b3e2dff514a5cfbd22bd57f9aefd81f064 / dc5b2b8d0ce9efb4c69418cde1ef11d010562ed7 / main
Changed paths / evidence spans / snapshot: backend/app/agents/pool.py::tick, release.py::_checked_target, workflow.py::approved_lineage, board.py, db/workers.py, scheduler reservation and workspace/merge.py, frontend/app/{workspace,worker-queue}.tsx, tests and architecture.
Decisions and dependencies (scope + status): At most two independent workers share an immutable managed input. Publication waits for sibling reviews. Later verified branches may follow confirmed approved targets only, with fresh comparison and verification when the inputs differ. Merge conflicts and unreviewed combined file changes block with a reason.
Capability grant/policy version / outstanding request: Single-use queue tickets, operator commit and exact candidate approvals, branch and intent guards, transactional worker checks and compare-and-swap publication remain enforced. No external branch writes.
Actual commands and results / artifacts: managed-reg.log 6 offline checks, managed-scope.log 4 checks, managed-signed.log signed-in Codex with two workers plus a dependent task, managed-ui2.log signed-in Playwright UI and Docker checks all passed. Screens reviewed at .graphsync/evidence/t15/managed-{queue,hold-light,hold-dark,recheck,merged}.png. TypeScript noEmit passed. Docker verified preceding restart changes via restart-self.log. Local app 3052/8052 refreshed and checked, schema 14, no integrity violations.
Known uncertainty / clarification / next step: Overlapping files require fresh review. Dedicated integration targets are local only. Unapproved target changes remain blocked.
```

### Signed-in account defaults and automatic standalone setup

```text
Task ID / state / attempt: T13.8 / verified on product branch, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / dc5b2b8d0ce9efb4c69418cde1ef11d010562ed7 / 4c1b2806e288d8fdbb38781626be14597967e3cb / main
Changed paths / evidence spans / snapshot: backend/app/projects/{models,store}.py, contracts/domain.py, agents/{local,project_checks,board}.py, frontend/app/workspace.tsx, generated API, fixtures, tests and docs.
Decisions and dependencies (scope + status): Codex is the default for newly submitted work. Preserve historical local-only approvals. Previously configured OpenCode is retained. Standalone test setup inspects then pulls the pinned official image only when missing. No project bytes in the public image request.
Capability grant/policy version / outstanding request: No new harness scope. Existing board confirmation, local Docker engine only, trusted runner pin, public dependency traffic, isolated execution without a mounted checkout or inherited API secrets.
Actual commands and results / artifacts: 10 focused tests in codex-default-test.log passed, TypeScript noEmit passed. standalone-live.log forced the first cache lookup to miss and verified the actual pinned Docker pull plus real offline Node and Python runs. Playwright live-board.spec.ts passed with signed-in client in board-real-final.log. Project skill loading, System 1 and coding models, chat to task, cancellation, clarification, review, build, tests and merge verified. Inspected dark/light desktop and mobile screenshots including board-review.png, question-light.png, chat-mobile.png, queue-error.png and merge-light.png.
Known uncertainty / clarification / next step: Delivery does not imply compliance. Ollama remains an optional explicit single-file tool. Fresh OS prerequisites and release packaging are separate work.
```

### Bounded repairs following reviewed output

```text
Task ID / state / attempt: T32.1 / verified on product branch, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / 4c1b2806e288d8fdbb38781626be14597967e3cb / ce79957adff677fae5a5b347621bdddea319792d / main
Changed paths / evidence spans / snapshot: backend/app/agents/{board,repairs,repository}.py, scheduler/service.py::enqueue_repair, db/verification.py::for_output, frontend/app/workspace, API types, local review and managed browser tests.
Decisions and dependencies (scope + status): Board review can authorize one new scoped attempt when a committed branch fails checks or a combined candidate conflicts. Preserve original task, dependency edges, budget and historical outputs. Provide only a sanitized reason and safe diagnostic lines to the next Codex run.
Capability grant/policy version / outstanding request: Local only. A current version, latest completed attempt, failed evidence, current target, enabled policy, active run, dependency and attempt capacity checks are required. The checkbox discloses the single follow-up and can be cleared. Approval of a previous branch never authorizes a new commit or merge.
Actual commands and results / artifacts: repair-output1.log 3 focused recovery tests passed and repair-limit.log confirmed denial at the budget. Signed-in Playwright managed.spec.ts filtered to automatic repair passed in repair-ui.log. A real Git conflict resolved into both JSON properties after a fresh Codex attempt. Checked managed-repair-choice, managed-repaired and managed-repair-merged screenshots in both themes. TypeScript passed. host-reg13.log ran before the repair addition, with 232 passes and 20 optional skips.
Known uncertainty / clarification / next step: No automatic merge authorization. Failed dependency setup needs its external cause addressed. Operator intervention is required if the repair allowance runs out.
```

### Windows distribution and release verification

```text
Task ID / state / attempt: T52.2 / verified on product branch, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / ce79957adff677fae5a5b347621bdddea319792d / 9004e5a4a0e0c4dae19b754af61d7c72a6bba6b6 / main
Changed paths / evidence spans / snapshot: scripts/package_windows.py:49-209, scripts/desktop.py:47-146, scripts/smoke_windows.py:30-104, scripts/portable_board.cjs:1-34, Windows launchers, frontend/next.config.ts, notices, README and docs/WINDOWS.md. See docs/RELEASE.md for evidence across T50, T51 and T52.
Decisions and dependencies (scope + status): Ship a local Windows x64 ZIP with a standalone Next.js build and private Python and Node runtimes. Keep Git, the Linux Docker engine and the user's native Codex account external. Each installation owns its local state.
Capability grant/policy version / outstanding request: Loopback and per-launch API credential. Archive excludes workspace data and credentials. No remote delivery, signing or merge authority requested.
Actual commands and results / artifacts: scripts/package_windows.py and scripts/smoke_windows.py passed. portable-web.log, portable-zip.log and portable-launch.log record the production build, extraction, interactive registration, restart persistence, anonymous API denial and database checks. ZIP SHA-256 cf4f41fa2c328b27c296f676d5dbd135ede6033339e8a8f290d2576cbb740ba1. Source server refreshed on 3052 and 8052 at this revision.
Known uncertainty / clarification / next step: Unsigned. Isolated profile on the same Windows machine. Separate signed-in workflow runs used the source services. Fresh OS validation, independent reviews and main integration remain outstanding.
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
Task ID / state / attempt: T50, T51, T52 / running / 1
Agent / worktree / branch / base SHA / head SHA / target: lead plus three specialist agents / isolated worktrees under .local/share/opencode/worktree/2b7313 / codex/full-factory-build and agent/* / 0fff769 / pending / main after integration
Changed paths / evidence spans / snapshot: Agent E2E owns the end-to-end backend and Playwright tests. Agent QA owns security/recovery tests and docs/QA_REPORT.md. Agent Docs owns docs/DEMO.md and docs/UNSUPPORTED.md. Lead owns README.md, docs/TODO.md and config.
Decisions and dependencies (scope + status): final verification must be honest about simulated workers, absent hosted keys and absent real Codex process. No fabricated timings, pass values or provider usage. All views remain revision-bound.
Capability grant/policy version / outstanding request: existing local operator authentication and deterministic policy. No production key or remote deployment is exercised.
Actual commands and results / artifacts: wave 3 agents launched; lead has not integrated or verified their code yet.
Known uncertainty / clarification / next step: wave 3 integrated with 201 backend tests passing (8 optional skips), production build, node origin tests, and every Playwright mode including e2e and security. No hosted key, live Gemini/Cloudflare/Codex process or real provider token measurement was exercised. T13, T14, T19 and T31 remain open where acceptance requires a real worker or separate preview origin and was not met. The lead branch `codex/full-factory-build` was fast-forward merged to main at bea1ba9.
```

### Desktop and knowledge integration

```text
Task ID / state / attempt: T52.3 / integration checks passed / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/product / 4501a9874e61da4c160336b27083d0ff7d04c15b / e4e57e4c2edaf280b8613a35010a66aebdb171a7 plus merge resolution / main
Changed paths / evidence spans / snapshot: README.md and docs guides, root Git and editor settings, backend/app/db/database.py::migrate and migrations 014–019, app/main.py::lifespan, knowledge/decisions.py, app/projects/overview.py::WorkspaceComparison, frontend/app/workspace.tsx, projects/[id]/[section], API proxy, generated types and integration tests.
Decisions and dependencies (scope + status): Preserve main migrations 001–013. Backfill missing knowledge tables for desktop versions 9–14 before applying remaining desktop migrations. Keep both facts services and both chat modes. Permissions controls Codex policy at /permissions. The task catalog retains /capabilities. Keep the pinned PR research separate from the retired fixture comparison.
Capability grant/policy version / outstanding request: User authorized merging into personal GitHub main. No force push, public deployment, release signing or provider credentials required.
Actual commands and results / artifacts: Local .graphsync/merge-backend.log covers 81 selected unittest cases. Corrected a test accessor and isolated fixture Git configuration, then reran only those two cases. 80 passed in total, one POSIX-specific skip. All 12 legacy database variants upgraded successfully. See merge-walkthrough.log, merge-build2.log, merge-ui.log, merge-board.log and merge-connected.log. Next production build passed after disambiguating branch comparisons. Six Playwright tests passed across both navigation surfaces. Inspected desktop and mobile screenshots, both themes, permission errors and link spacing. docs/images/board.png uses a disposable repository. Local launcher upgraded the backed-up desktop database from 14 to 19. Integrity and foreign keys passed. Board and health returned 200, anonymous projects returned 401, unknown execution route returned 404.
Known uncertainty / clarification / next step: Focused local checks only. The earlier Windows ZIP and signed-in provider results are tied to their recorded revisions. They were not republished or remeasured for this merge.
```

### Monitored Kardoi project

~~~text
Task ID / state / attempt: T50.1 and T50.2 / verified on the GraphSync working branch, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/kardoi-session / 5c73d82e3568ceb58ad653ea7aaf2e3cdaefef60 / 04f2ed7cb4215852bf548f1b76bf1ff800ab969a / main
Changed paths / evidence spans / snapshot: 2a5bca0 session.py::CodexSession and repository.py::generate, start, session tests, docs/CODEX.md and .env.example. 04f2ed7 preview.cjs::capture, project_checks.py::_RUN and tests/test_projects.py::test_real_preview_and_scoped_png. Kardoi was a separate local project at base b7586b6. Its factory/integration/cb9b50344734 and main point to 4b79a60f2d5387461d1af6e705588b42dc6735f4.
Decisions and dependencies (scope + status): The operator prepared the initial scaffold, tests and browser checks. Signed-in Codex ran gpt-6.1-sol with low effort on each of seven board tasks, including the local server and icon. The operator launcher draft was excluded. All seven cards were reviewed and merged locally. The board recovered after a server restart between tasks. No global model change.
Capability grant/policy version / outstanding request: User requested local server update, monitored Kardoi implementation and checks. GraphSync reviewed proposals, branch verification and candidate checks used the managed project scope. No remote push or deploy.
Actual commands and results / artifacts: Focused unittest reports in .graphsync/kardoi-session.log (18 passed), kardoi-resume.log (4 passed, 1 opt-in skip, overlapping selection) and kardoi-preview.log (13 passed including Docker and Chromium). Initial preview output stopped at 146176 bytes with EAGAIN. After the write fix, all three frame sizes passed with zero page and request errors. Run IDs ee85c815-e702-4a00-bed9-16b81a3565ca, 4cba35b8-9f44-4f9e-8a0c-7dda2cf501ee and dd856713-1c9c-4588-b5e9-c12edaea7372. Local .graphsync/kardoi/receipts.json records seven model, effort and check results. Final proposal 67ad4270-802b-4230-83a6-fe94a1bfe122 passed npm run build and npm test (8 cases). Browser checks covered CRUD, stale edits in two tabs, filters, keyboard controls, backup, invalid and canceled restore, offline reload and storage errors. Long labels passed at 320, 390, 768, 900 and 1280 pixels. Live evidence includes live-board.png, live-phone.png and storage-error.png.
Known uncertainty / clarification / next step: Browser checks used local Chromium profiles. Kardoi stores data in the current browser. GraphSync model settings are scoped to the local server process. The GraphSync changes remain on the working branch.
~~~

### T50.3 local routing, project evidence and agent context

~~~text
Task ID / state / attempt: T50.3 / verified on the working branch, main integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/kardoi-session / e9948ca5bf1b4398c77d7dc4473da6950392d1bb / 2d2a13d3ea3aa8d796cb487ee2a256da1aba9462 / main
Changed paths / evidence spans / snapshot: agents/routing.py::route, agents/prompt_text.py::prompt_text, agents/harnesses.py::codex_json, local.py::bounded_prompt, release.py::publish, knowledge/graph.py::publish_workspace, facts.py::publish_index, scripts/desktop.py::launch. Workspace board, ProjectGraph, Living, local skill preview proxy, related tests, CODEX and env docs. Kardoi 4b79a60f2d5387461d1af6e705588b42dc6735f4 on main and factory/integration/cb9b50344734.
Decisions and dependencies (scope + status): Desktop System 1 uses a single local Ollama choice plus deterministic candidate ranking. Failure uses rules. Codex gets plain-text input with verbatim code. Its protocol and validated replies remain structured. Stable symbols have revision-specific observations. Managed releases attempt publication after durable integration. Test-derived behaviors are inferred. Board cards remain on the target branch.
Capability grant/policy version / outstanding request: User requested local routing and disabled skill listings. Reviewed three local excerpts with no enablement. After UI-only steering, used browser interactions for Kardoi. No new Kardoi tasks, push or deployment.
Actual commands and results / artifacts: Targeted Python unittest routing (10), prompt text (3), publication, release, fact mapping and branch isolation checks passed. A mistyped branch test selector was corrected to BranchIsolationTest. The same-symbol regression failed on live main before the observation ID fix and passed on both branches afterwards. Local logs in .graphsync/kardoi include test-d1.log, test-identities.log, test-scope.log, test-prompt.log, test-chat-order.log, local-board-routing.json. Desktop production build succeeded. Chromium Playwright UI checks verified seven Done cards, branch switching, keyboard focus, local skill review, both graph themes, test paging, source inspection, phone layout and offline recovery. Evidence includes kardoi-knowledge-graph.png, kardoi-kg-light.png, kardoi-kg-small.png and graph-offline.png.
Known uncertainty / clarification / next step: Partial index coverage. Installed D1 handled the status question locally before the text change. Plain-text turns were tested offline. Offline o200k_base prompt samples including shared instructions measured 488 to 413 and 13172 to 11727 tokens. No claims of production or quota savings. Full suite and historical worker sessions were not rerun. Integration lead owns main.
~~~

~~~text
Task ID / state / attempt: T50.4 / verified on the working branch, main integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/kardoi-session / 6a922480e5bf1b8a129c43b64720190ba1fc4723 / bd231c9b751e200ea1799b09b29ad2b2cd130bd7 / main
Changed paths / evidence spans / snapshot: agents/repository.py::EditMismatch, turn_files, generate, check and visual_evidence. agents/project_checks.py::preview_only, release.py::_report and verification.py::record. db/verification.py and generated client add optional baseline_sha and default-empty baseline_frames on VerificationRun. frontend/app/verification.tsx::Difference and evidence.css, README and focused tests.
Decisions and dependencies (scope + status): Use approved source for bounded diagnostics without fuzzy writes. Suppress unchanged file bodies in a retained thread. Reject a repeated identical invalid batch on the same candidate. Render standalone web changes through existing isolated Chromium. Require captures for supported web proposals, reuse scoped artifacts or capture the base without running its tests again. Label the initial build without a prior page. Pixel differences measure appearance only.
Capability grant/policy version / outstanding request: User authorized GraphSync implementation and local server update. No change to grants or Kardoi source, no remote push. Kept original records. A prior task branch without a capture was checked through Verification.
Actual commands and results / artifacts: Python unittest selectors covered retry, access, empty source, restart, clarification, checks, branch and release scope. Initial new test collided with fixture extra.js and a restart overlapped schema edits. Corrected fixture and retested both successfully. GRAPHSYNC_PREVIEW_SMOKE=1 test_static_task_records_actual_tests_and_paired_frames passed with fixed edits, actual Docker Node tests and six captures. Regenerated OpenAPI types. Desktop production build launched. Playwright inspected light/dark, focus, narrow layout, comparison, missing captures and branch changes. Local .graphsync/kardoi/Kardoi-evidence.zip contains sanitized counters, results and screenshots for 0a527544 and af287ac7. Browser behavior replay used matching input fingerprints.
Known uncertainty / clarification / next step: Two retries failed on the same punctuation mismatch before tests. Per-message offline replay 6124 to 335 o200k_base tokens. No new model call or provider savings claim. Scope is supported single-root pages at load. Interaction checks are separate. No full suite or main integration.
~~~

~~~text
Task ID / state / attempt: T50.5 / verified locally, main integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/kardoi-session / 4deb44189aeda9efbb3a17d58764b879a40d8bf0 / f21672928cc557b1065ea717f8c7a0af748c0865 / main
Changed paths / evidence spans / snapshot: agents/routing.py::WORK_LABELS and REPAIR_LABELS, repository.py::_optional_terminator, small_inventory, rank_sources, check and generate, prompt_text.py::prompt_text, session.py::start and project_checks.py::CheckFailed. Updated README and focused tests.
Decisions and dependencies (scope + status): Use user intent for local classification. Preserve optional JS call terminators only for unique whole statement blocks on both sides checked by Tree-sitter. Record adjustments and retain review. Include eligible markup and CSS in standalone checks. Limit repeated context, omit encoded blobs from repair prompts, bundle small inventories without extra tools.
Capability grant/policy version / outstanding request: Local server refreshed, Sol low via UI, policy 1. No additional grants. Both benchmark proposals left for review, no external push or integration.
Actual commands and results / artifacts: Python unittest batches 26, 21, 1 passed with some overlapping changed paths. D1 local probes reproduced abstention with old labels and debug with intent labels. Prior session 6caa8c36fd1e replay matched 8465067a. UI experiment f2bd0c17 requested three files and exposed missing HTML in Docker, costing 75276 Codex tokens. Unmodified first proposal passed 12 tests after sandbox fix. Final UI task 4310e984 on 0a527544, receipt 8fdfd2c7e32d, record 2b638e07-8573-402e-8786-aaf67ae0eed0, checked inputs 39f7fbfa. 13273 Codex tokens and 276 local tokens, one turn, five tests passed and six browser captures with zero errors. Evidence in ignored .graphsync/kardoi/GraphSync-follow-up.zip.
Known uncertainty / clarification / next step: No full suite. Scope is one local project, differing test coverage and variable generation. Token counts do not predict price. Both new trials used 88549 Codex tokens total.
~~~

~~~
Task ID / state / attempt: T50.6 / verified locally, main integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/kardoi-session / bd9ddf5eeb911eb0426e2c0224290901146473ff / a04b9dd36e77341b45ee79f0abd41286d2f52be7 / main
Changed paths / evidence spans / snapshot: agents/retrieval.py::branch_index, select, excerpts, agents/repository.py::generate, apply_edits, agents/routing.py::choose_symbol, prompt_text.py::prompt_text, session.py::turn, ingestion/indexer.py::index, focused tests and execution docs.
Decisions and dependencies (scope + status): Limit worker scope to selected source on the task revision. Reuse structural observations and project a task graph beyond the display ceiling. Local D1 chooses a candidate. Keep fallback ranking available. Omit the native tool when selected graph excerpts fit and restrict edits to reviewed ranges.
Capability grant/policy version / outstanding request: Existing policy and grants. No new authority. Refreshed local D1 and desktop servers on loopback. No remote publication.
Actual commands and results / artifacts: Python unittest logs under .graphsync/kardoi. t506-focused 37 of 38 passed, corrected usage reset in t506-limits (11 passed). t506-review 8 of 9 passed, corrected platform-dependent line comparison and moved assertions outside worker in t506-denial (1 passed). Focused batches overlap. HTTP health and workspace list returned 200. Pygments 156d85fdd18d34427fe893527e71da91dcfb0eb5. Codex Sol low thread suffix 7158ffa3f756 used 87482 tokens. Graph with read tool used 13590. Final 8c21088fe7ce used 6908, zero reads. Local tokens 161, 313 and 313 respectively. Independent offline pytest showed 8 failures on base, 85 passed on baseline and 86 on final. Final local selection replay matched both paths and all ranges. date-fns a9739fb3e5384a810e90d7376446f6d84ecc5029 reused 1726 indexed files. Evidence .graphsync/kardoi/GraphSync-retrieval-evidence.zip SHA256 875a216e3084f5faed5b53ca98cfc9df0e623706d07be87c036bf6e81469d8bc.
Known uncertainty / clarification / next step: Pygments unpinned requirements blocked normal verification on every run. The independent acceptance harness exercised proposals without merging. One paired task, no full suite or price inference. Retrieval for ambiguous symbols and dynamic imports remains heuristic.
~~~

~~~
Task ID / state / attempt: T50.7 / verified locally, main integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/kardoi-session / abc38b33064f8c1d10c415b49aa42eace7325bf9 / c1a3805e8339506bc035c583c4160c44a5577ee4 / main
Changed paths / evidence spans / snapshot: agents/repository.py::apply_edits, generate, repairs.py::compact_failure, routing.py::work_intent, prompt_text.py::prompt_text, session.py::token_breakdown, execution docs and focused tests.
Decisions and dependencies (scope + status): Reuse exact reviewed and authored text on the authenticated thread. Move volatile metadata behind stable task inputs. Keep full redacted verification logs, send compact diagnostics. Separate the primary deliverable from secondary test instructions for D1.
Capability grant/policy version / outstanding request: Existing project grants. Local benchmark on fixed Pygments d29ce12e78c325b26807090562490f43a4285541. No publication. GraphSync proposal paused for review in the separate benchmark database.
Actual commands and results / artifacts: Python unittest 40 focused and 1 line-boundary check passed. D1 probes matched 4 intents. Refreshed desktop health endpoints and project list returned 200. Both Sol low sessions built wheels, failed the same two checks, repaired once, passed 79 checks and 17 cross-checks each. Thread e43426cfa4ce used 11058 tokens excluding cache vs 12328 on 88e6de8c045f. GraphSync used 871 local tokens. Verified .graphsync/kardoi/Pygments-cache-rerun-evidence.zip SHA256 4acb3e470656bc1fb30f20d4ea1dcf00f9d299b547e0c894736b2ea298082de8.
Known uncertainty / clarification / next step: One matched rerun. Provider controls caching. First GraphSync request had zero cache hits. Host skill metadata was still present despite the client flag. Full upstream suite and monetary savings unverified.
~~~

~~~
Task ID / state / attempt: T50.8 / partial, cross-session hits unverified / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/kardoi-session / 98e37cc3c79e65ea16319570461da5488a13b406 / 496e2261ca714989df1e72893362497c3528b624 / main
Changed paths / evidence spans / snapshot: backend/app/agents/session.py::_Server.host_skills, CodexSession.start and turn, prompt_text.py::prompt_text, repository.py::generate, test_codex_session.py, test_prompt_text.py, README.md and docs/CODEX.md.
Decisions and dependencies (scope + status): Confirm host skills disabled in the child process, sort approved skill and source blocks before task fields, preserve separate histories and record first-turn usage. Host references 37 to 0. Matching opening messages and 4235 shared body characters yielded zero cached tokens in independent thread cc6d7a25d6c6. Codex app-server 0.179.0-alpha.5.1 exposes no shared prompt cache key for these calls.
Capability grant/policy version / outstanding request: Existing restricted grants, local Pygments d29ce12e78c325b26807090562490f43a4285541, Sol 6.1 low and D1. No publication or account configuration writes. Proposals paused for local review in benchmark databases.
Actual commands and results / artifacts: unittest batches 19, 8 and 4 passed with overlap. Refreshed desktop endpoints HTTP 200. Thread c299dc7873c5 used 9995 excluding cache through original checks vs 12331 on 940a6979bcfc. Swapping tests caught empty name highlighting. Follow-up 29a353f4aa35 used 5618 more. Both passed 96 checks across runs. Repeated affected swaps after correcting Windows JSON decoding and verified fingerprints. Local D1 1282. Separate cache probe 5560. Offline audit passed for .graphsync/kardoi/Pygments-session-cache-evidence.zip SHA256 9f1e62750f9ca29e0911a7cd100a0e381a42263e1fc7a0caa8c5d7f3672441b0.
Known uncertainty / clarification / next step: Provider cache routing outside GraphSync. No cross-session hit demonstrated. Recheck if a supported shared cache control becomes available. Matched test coverage across runs, no full upstream suite or price claim. Receipt storage and stricter catalog validation checked offline after live measurement.
~~~

~~~
Task ID / state / attempt: T50.9 / verified locally, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/kardoi-session / 3adc0dbbddce6abddeed3c3afc2f57c4c60ea819 / f9323441c7801784b7e564507d3264d52f3c7a9d / main
Changed paths / evidence spans / snapshot: backend/app/agents/{access,board,repairs,repository,session}.py, db/workers.py, scheduler/service.py, frontend/app/workspace.tsx::HarnessPanel, typed client, tests and operator docs.
Decisions and dependencies (scope + status): Retain dormant review metadata, bind single-use repair to task, attempt, snapshot, preview and previous thread, validate the candidate and issue a separate scoped grant. Existing branch auto-repair and explicit failed check reports use the queue. Changed merge inputs require fresh context.
Capability grant/policy version / outstanding request: Local benchmark Pygments d29ce12e78c325b26807090562490f43a4285541. Sol 6.1 low, D1. New proposal paused. No remote publication or merge.
Actual commands and results / artifacts: 11 focused unittests passed. Playwright on a DB copy verified focus, both themes, mobile containment and stale preview denial. Updated local web/API health and projects returned 200. Initial and follow-up attempts c1128b85 and 6010a591 used thread be4b898153fc. Provider turn hashes matched. 135 checks per implementation. Resumed follow-up 3580 vs previous 5618. Total 13886 vs standalone 12934 excluding cache. Local D1 1155. Verified .graphsync/kardoi/Pygments-same-thread-evidence.zip SHA256 6f931e5597295c991289cf8a3ad0f9a9ce1f6c62f9e160685e4acc075457ea84.
Known uncertainty / clarification / next step: Single paired run with expanded regression checks. No universal cost claim or full upstream coverage. Live benchmark used board service before UI and recovery hardening. Main integration pending.
~~~

~~~
Task ID / state / attempt: T50.10 / verified locally, integration pending / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/kardoi-session / 31e3ffcf7b2231807ac972eaebcb879dc3ad134d / f616de1b0226fddb48ce0251f58e311559fc2f07 / main
Changed paths / evidence spans / snapshot: backend/app/agents/{session,harnesses,manifests,repository}.py, backend/app/cognition/redaction.py, focused tests, README and docs/CODEX.md.
Decisions and dependencies (scope + status): Omit native outputSchema only for WorkerTurn, validate locally, specify empty environments and skip unchanged graph evidence on matching resumes. Correct symbolic comparison false positives and halt repeated rejected edits. Retaining a live client did not resolve the cache plateau, so that experiment was removed.
Capability grant/policy version / outstanding request: Existing restricted repository grants, original approval rules, local Pygments d29ce12e78c325b26807090562490f43a4285541. No remote publication. Checked proposal awaits review.
Actual commands and results / artifacts: Three safety and seven focused tests passed. Updated local web/API and project list returned HTTP 200. Sol 6.1 low, 131 checks per implementation, thread 649fee49f7d6 reused 7793 of 7796 prior input tokens. Excluding cached input, 7718 vs standalone 12983, saving 5265. Diagnostics used 13445 and 14268 extra including one failed run. Local D1 3707 across three runs. python -B audit.py passed. Verified .graphsync/kardoi/Pygments-repair-cache-evidence.zip SHA256 8d971138a73f0e3b0ea807aaceda8be76d740b3b0b7dbc9f86ba211c94b71840.
Known uncertainty / clarification / next step: Single successful pair after diagnostics with differing initial hits. Both repairs together used 503 more than standalone. Provider internals unknown. Targeted tests only. Main integration pending.
~~~

~~~
Task ID / state / attempt: T50.11 / partial, verified locally, repair overhead remains / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/kardoi-session / 2eebd2009a48a338a7c387621486634a8d5a6339 / e3a9adb131079b0e25ee8f3d049313d8dae1e5cf / main
Changed paths / evidence spans / snapshot: backend/app/agents/repairs.py::_assertion_summary, compact_failure and _diagnostic, repository.py::PROMPT, backend/tests/test_prompt_text.py, docs/CODEX.md. Pygments d29ce12e78c325b26807090562490f43a4285541.
Decisions and dependencies (scope + status): Group complete pytest failures, keep concrete index mismatches and preserve raw sanitized logs. Ask for small edit anchors and tests across callers. Discarded output target after measured overhead grew. Old repair delta +710 input and -207 output. No new grants.
Capability grant/policy version / outstanding request: Local board service and native Codex CLI, existing permissions. Thread 160cc32a0bbb. Proposal paused for review. No remote publication.
Actual commands and results / artifacts: python -m unittest targeted checks passed (13 then 3 with overlap). Sol 6.1 low with local D1, 140 checks per side. 10733 vs 11789 tokens excluding cache. Repairs 3067 vs 1898. D1 reported 1135 on retained run. All four Sol runs 43856 excluding cache. Updated desktop endpoints returned 200. Extracted python -B audit.py passed. .graphsync/kardoi/Pygments-repair-comparison-evidence.zip SHA256 e78559b69c8c12f6df0bd08ba83dd9abf126d5a2a6ae1c038611d4dda4da776f.
Known uncertainty / clarification / next step: First diagnostic timed out on D1 startup. Cache warmness differed. Extra repair cost persists despite diagnostic savings. Prior patch input and empty-value failures remain. No full upstream suite or main integration.
~~~

~~~
Task ID / state / attempt: T50.12 / merged into local main / 1
Agent / worktree / branch / base SHA / head SHA / target: Codex / ~/.codex/worktrees/product/GraphSync / codex/kardoi-session / e5c14f55e4423fe48e0cfae721d41d25264cb04b / af2ee2cc9b810937199dad3ef8f64ee2327b9df6 / main
Changed paths / evidence spans / snapshot: README.md multi-file task costs, docs/CODEX.md repository execution limits, docs/CODEX_BENCHMARK.md Pygments comparison and docs/TODO.md.
Decisions and dependencies (scope + status): Fast-forwarded main from 5c73d82e3568ceb58ad653ea7aaf2e3cdaefef60 through T50.11 and the benchmark documentation. This supersedes earlier pending integration notes for commits on this branch. The repair cost issue remains open.
Capability grant/policy version / outstanding request: User authorized integration into personal GitHub main. Local evidence and the Pygments proposal stay outside the published changes.
Actual commands and results / artifacts: git diff --check passed. Extracted the T50.11 archive and ran python -B audit.py offline. All seven token table rows, both test totals, Markdown links and anchors matched. git merge --ff-only --no-overwrite-ignore succeeded.
Known uncertainty / clarification / next step: Documentation and integration only. No new provider calls. This benchmark cannot predict future token or monetary savings.
~~~
