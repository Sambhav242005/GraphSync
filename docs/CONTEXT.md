# CONTEXT.md — GraphSync Factory v2

## Product and intent
A local-first cognitive software factory. A human gives requirements, approves a plan and follows a Kanban board while multiple autonomous coding workers build, test, repair, optimize and integrate software. A living architecture and knowledge graph explain the actual system to both humans and agents. The same evidence is rendered as readable diagrams/prose for humans and compact typed records for agents. Fast models perform extraction, classification, retrieval routing and escalation; autoregressive models perform open-ended synthesis and engineering only when needed. This is a proposed architecture, not a tested product.

## Settled decisions (v2 supersedes v1)
| ID | Decision | Rationale |
|---|---|---|
| D01 | Python/FastAPI backend; Next.js/TypeScript frontend; uv/Bun | User-selected stack |
| D02 | Kanban-first: Identify → Build → Test → Optimize → Done | Human supervision by tasks, not chat |
| D03 | Own a unified, branch-aware four-layer knowledge graph | Structural (code), semantic (behavior), intentional (requirements/decisions), operational (tasks/errors/logs). Human-readable architecture is a first-class output |
| D04 | Reuse Python AST, Tree-sitter grammars, Git and optional LSP; do not reproduce Gortex in full | Own representation, evidence and semantics while minimizing maintenance |
| D05 | JEV-like System 1 decision adapter + Clairic-like extraction adapter + System 2 autoregressive adapter | Separate classification, extraction and synthesis. Model implementations and runtimes configurable |
| D06 | Gortex optional reference/baseline adapter, not a required production engine; RTK reused | Independent implementation of structural/semantic graph; no fork needed |
| D07 | Modular monolith, SQLite WAL, transactional outbox, SSE | Keep deployment simple; branch snapshots, policies and revisions persisted |
| D08 | Branch/worktree per attempt; multiple branches concurrently; gated integration | Isolated edits, revision-aware knowledge, controlled merges; no guarantee of conflict-free Git merges |
| D09 | Deterministic scheduling and authorization | Fast model recommends route/tools/skills, never grants privileges or executes unrestricted actions |
| D10 | Versioned context manifests and capability manifests | Targeted change delivery; actual hosted KV mutation out of scope |
| D11 | Existing MCP SDK and skills conventions; lazy discovery, per-agent task-scoped permissions | Only necessary capability metadata/instructions reach model |
| D12 | FactoryBench primary context retrieval efficiency; small freshness suite | No broad quality, scalability, safety, KV or MCP efficiency benchmark |
| D13 | Human clarification inbox and visual verification | Block affected tasks only; real test evidence and screenshots tied to revision |
| D14 | Codex initially via documented adapter, other agents pluggable | Capability probe; no assumptions about unsupported mid-session updates or telemetry |
| D15 | Branch-aware projections and cross-branch sharing rules | A proposed change on a feature branch must never appear as merged truth on main |
| D16 | Capability policy intersection and execution-time checks | System 1 reduces prompt/tool surface, deterministic policy enforces authority |

## Vocabulary
- Project: Git repository and factory settings. Run: approved plan execution. Task: bounded requirement with stage, execution state, dependencies and acceptance checks. Attempt: individual worker session on a branch/worktree.
- Branch view: named ref resolved to immutable commit plus optional worktree overlay (hash of dirty content and generation); branch name alone is not a revision. Integration view: explicitly chosen integration branch/commit, never automatically all branches combined.
- Evidence: commit + path + symbol/span + content hash, note, approved decision, structured event or artifact. Facts have scope, status, evidence and revision. A model output is a candidate, not proof.
- Structural graph: files, directories, imports, symbols, calls, routes, tests, Git provenance. Semantic graph: feature behavior, flows, contracts, error paths. Intentional graph: approved requirements, reasons, proposed decisions. Operational graph: agents, tasks, builds, logs, blockers, clarifications.
- System 1: bounded classification/ranking/selection (JEV-like) and structured span/value extraction (Clairic-like); deterministic parsing/rules precede models. System 2: autoregressive model for synthesis, ambiguity, complex diagnosis, coding and planning.
- Capability: versioned skill, MCP tool or native tool; catalog metadata is compact; schema/instructions loaded on demand. Policy: human-approved authorization ceiling; grant: scoped expiring capability selection for an attempt. Skills are instructions, not privileges.
- Context manifest: selected evidence, branch/overlay/revision and bounded content; capability manifest: selected allowed tools/skills + policy version + expiry. Delivered ≠ understood.

## Model and dependency notes
Use the user's existing local JEV-like model via a verified adapter. Do not assume arbitrary JEV implementations support dynamic choice lists, calibrated probabilities or a specific endpoint. Probe supported input/output; use deterministic allowlisted ranking fallback or small structured-output autoregressive model if necessary, visibly label fallback. Extraction can use Clairic-like adapter or a lightweight entity/relation/structured extractor (e.g. GLiNER-family candidate); verify model license, runtime, hardware, schema support and accuracy before selecting. A model may extract stated facts; it cannot establish unstated behavior or intent by itself. Use source-backed synthesis for complex feature explanations. No fixed model size, latency, cost or performance claim. Store model and adapter version in evidence and telemetry.

References for implementation lead: https://github.com/zzet/gortex (optional comparison, inspect release/API/license), https://github.com/rtk-ai/rtk (pinned executable, verify license and supported commands), https://tree-sitter.github.io/tree-sitter/ , https://git-scm.com/docs/git-worktree , https://modelcontextprotocol.io/ ; Cloudflare talk supplied by human: https://youtu.be/cYcYfM9Mvwo (design inspiration, not a claim of equivalent model behavior). Verify exact model identifiers, licenses and interfaces at setup. Never send private source/logs to an unapproved remote model.

## Explicit non-goals / open decisions
No measured improvement yet; no full Gortex clone, no general IDE, no own inference server, no real hosted KV mutation, no unrestricted SQL writes, no auto-push/deploy. Collective KG extraction quality is future research; write safety, software quality, agent scaling, KV and skills/MCP efficiency are not FactoryBench research claims, but normal engineering/security tests remain required. Open choices: exact model/runtime, supported language coverage, embedding model, agent host capability enforcement, sandbox OS, dependency pins, hackathon rules. Record changes and unsupported features honestly. No automatic fallback from sandbox to unrestricted execution.
