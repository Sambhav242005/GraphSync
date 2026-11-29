# PLAN.md — Parallel implementation and integration v2

## Goal and ordering
Build the complete target architecture with small independently mergeable slices. Python + Next.js. Do not create a manager LLM that constantly polls workers. Human/lead freezes contracts before parallel edits; factory later orchestrates itself. No schedule or performance guarantee. All branch/permission/knowledge behavior described here is planned, not yet implemented.

## Bootstrap (T00 first)
Create repo skeleton and initial integration commit; choose factory-owned integration branch, ensure human checkout untouched. Freeze Pydantic contracts, event envelope, branch snapshot identity, graph/evidence schema, task/integration lifecycle, capability policy/grant/adapter ports, frontend tokens and ownership. Pin versions and dependency hashes where available. Verify Git worktree support, parsers, RTK, optional Gortex baseline, Codex host/gateway enforcement, actual JEV-like model interface and extraction adapter. Record model support and limitations in CONTEXT. Keep private grader outside all worker mounts. No automatic remote operations. One lead owns lockfiles/migrations/shared contracts.

## Parallel ownership
| Worker | Owns | Tasks / boundary |
|---|---|---|
| Lead / architect | root, contracts, shared migration approval, merge queue governance | T00,T50,T52; freezes APIs, no duplicate implementation |
| Kernel | db, projects, scheduler, telemetry, notifications | T01,T10,T11,T14,T16 backend,T32,T38 lifecycle; no model internals |
| Execution | agents, workspace, verification | T12,T17,T13,T30,T31 backend,T25 delivery; no direct policy bypass |
| Indexer | ingestion/parsers, Git/file events | T28,T29; structural scope and provenance, no full Gortex clone |
| Knowledge | graph, retrieval, context, semantic units | T20,T22,T23,T24,T25,T36; source-backed, branch-specific |
| Cognition | model ports, extraction, decision and synthesis adapters | T21,T35, support T36/T37/T38; model recommendations not grants |
| Capabilities/integration | capability catalog, policy, gateway, MCP/skills, RTK/Gortex adapters | T03,T18,T34,T37; deterministic enforcement; no broad credentials |
| Frontend | app shell, feature folders, typed client | T02,T15,T16 client,T19,T26,T27,T31 UI,T33,T39,T44; split by folder if needed |
| Evaluation/QA | factorybench, independent grader, verification reports | T04,T40–T45,T51; do not modify product metric source for score |

One primary owner per task, supporting worker via agreed contract. Split frontend into shell/board, architecture/knowledge, workspace/agents/permissions, verification/benchmarks only if enough workers; shell lead owns routes/shared components/lockfile. Backend migration changes via lead review. Each worker gets own `factory/<run>/<task>/<attempt>` branch and worktree, distinct writable root. During bootstrapping use manual claims and approved tools; do not rely on the not-yet-built permission engine.

## Waves and integration gates
### A — Foundation
T00 then T01/T02/T03/T04 in parallel. Freeze graph/policy ports. Gate: clean bootstrap, actual dependency health, typed interfaces, independent fixture hash. No shared root collisions.
### B — Parallel work and secure execution
T10–T19 according to dependencies. Build branch management, scoped policy/gateway before real privileged agent dispatch. UI connects board and workspace. Gate: two real workers concurrently on different branches, same relative file isolated, conflict/stale target handled by candidate merge, denied tool blocked, state survives restart. Do not claim no Git merge conflicts.
### C — Perception and shared cognition
T20–T29, T35/T36, T23–T27. AST and Tree-sitter in parallel with model adapters and graph schema. Use deterministic parsing before extraction; build readable semantic unit from actual code with evidence. Gate: main vs feature snapshots distinct; user asks evidence-backed question, code change invalidates only affected units, dependent agent gets current scoped delta, unrelated branch unaffected. If JEV/extraction endpoint unsupported, label fallback; no claim of verified fast-model benefit.
### D — Capabilities, decisions, verification
T34/T37/T38/T39 and T30–T33. Gate: scoped catalog selection, lazy load, revoke/deny tested, real log triage and human clarification, unrelated tasks continue, real preview/artifacts tied to SHA, merge gate rechecks target and tests. No fake model tool list if provider cannot restrict it.
### E — Evaluation and delivery
T40–T45, T50–T52. Primary comparison B=Gortex+RTK vs D=own graph+RTK System1+2, same inputs/models/budgets; C optional diagnostic. Count maintenance and local compute, exact retrieval accuracy and freshness, no new research benchmarks. Run actual experiments, preserve errors, label small samples. Merge dependency order through lead, run targeted/end-to-end checks and visual inspection. Final demo discloses unavailable components and partial language/model coverage.

## Worker prompt template
```text
Read AGENTS.md and relevant TODO/PLAN/ARCHITECTURE/SPEC/DESIGN sections.
Your task IDs: [IDs]. Own only [paths]. Worktree and branch: [path/ref],
base SHA [sha], integration target [ref]. Do not modify human checkout,
other worktrees, shared contracts, migrations or lockfiles without lead approval.
Use approved tool/skill scopes only. Follow deterministic policy and record evidence.
Use actual parser/model/provider capabilities; do not fake integrations or results.
Record source revision, decisions, dependencies and uncertainty in handoff.
Run relevant tests and inspect diff/screenshots. Commit scoped changes, submit SHA
for candidate merge. Do not merge or push directly. Report blockers/questions early.
```

## Integration protocol
Lead freezes shared interfaces; workers publish small commits with base/head and evidence, not giant chat transcripts. Request contract changes via structured decision/clarification. Integration worker serializes candidate merges, checks expected target SHA, conflict, actual diff, allowed paths, tests and approval. Revalidate on target change; no force-push, no destructive auto-clean. Merged graph generated from final commit; branch-local fact stays proposal until confirmed. Use branch scoped reservations; cross-branch contract reservations only when needed. Reconcile after restart. Worker capability grants expire/revoke; policy checked at each invocation. Model fallback may recommend safe minimum but cannot escalate rights. If provider cannot enforce, use restricted adapter or mark blocked.

## Demonstration sequence
1. Create/open project, approve task plan and show Kanban; two real agents with distinct branches/worktrees.
2. Show JEV-like router's compact permitted candidate set, selected skill/MCP/native tools and deterministic deny (e.g. frontend cannot deploy). Inspect actual exposed tools and fallback state.
3. Open Living Architecture at system/feature/code levels, ask how authentication works, follow exact evidence. Show note and structural change in own graph.
4. Change endpoint on feature branch; show main still old, explicit cross-branch proposal, affected worker context update. Merge candidate after checks; show integration view updated only then.
5. Trigger real log/clarification, demonstrate affected task waits and human answer becomes decision; unrelated tasks continue.
6. Show actual preview/test evidence and optimization/repair loop. This is functional demo, not superiority benchmark.
7. FactoryBench B/D measured totals and accuracy, tokens per correct, maintenance costs, small freshness suite. Include failure/sample limits and model availability. Credit parsers, RTK, Gortex baseline, model providers. Claim only what data supports.

## Fallback / triage
Prioritize functioning board + two branch views + own structural graph + evidence-backed semantic projection/Q&A + scoped grants + small eval. If model adapter unavailable, deterministic fallback clearly labeled (not evidence of System 1 model speed); extraction may use bounded structured autoregressive fallback. If Gortex baseline unavailable, report primary comparison incomplete; do not invent data. If hosted usage unavailable, report payload token estimates separately and no exact billed claims. If tool host cannot enforce permissions, disable unsafe execution; if live context injection unsupported, next turn/session only. If preview incomplete, show actual revision-linked artifacts or unavailable. Never present fixture data as measured. All exclusions in SPEC remain deliberate; normal engineering tests still required.
