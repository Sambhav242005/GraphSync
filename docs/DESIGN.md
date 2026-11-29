# DESIGN.md — GraphSync Factory v2 UI/UX

## Product experience
Board-first, project-centric, evidence-driven. Keep the Kanban board the default workspace and make Living Architecture a first-class view. Humans should not need to interpret a dense graph of functions to understand the application. Agents and humans consume different projections of the same evidence, not independently maintained documentation. No chat-first layout, full IDE or decorative analytics dashboard. Desktop-first, responsive monitoring, light/dark themes, compact typography and resizable panels. All data is from scoped backend APIs, not duplicated business logic.

## Navigation
| Route under `/projects/[id]` | Purpose |
|---|---|
| `/board` | Default Kanban; task inspector, dependency view optional |
| `/architecture` | Living system, feature and source architecture, branch comparison |
| `/knowledge` | Four-layer graph, evidence and human Q&A; read-only SQL |
| `/agents` | Workforce, sessions, model routing, context and grants |
| `/workspace` | Branches/worktrees, diffs, reservations and merge queue |
| `/decisions` | Clarifications, human approvals and decision history |
| `/verification` | Real preview, screenshots and tests by revision |
| `/benchmarks` | FactoryBench context efficiency and freshness |
| `/capabilities` | Catalog, skills, MCP, native tools, model routing, policy/grants |
| `/settings` | Providers, local models, limits, integrations, security |
Global `/projects`, `/projects/new`. Left collapsible navigation, top project/run/branch selector, connection and pause controls, clarification inbox badge, command palette and global Ask Knowledge. Status strip: index freshness, System 1/extractor health, RTK, pending updates. Gortex shown only if installed/enabled. Right inspector context-sensitive. Branch selector must resolve an immutable snapshot and show commit short SHA, dirty overlay badge and freshness status. Default integration view; changing branch updates every scoped panel and invalidates incompatible selection.

## Board (primary)
```text
┌────────────────────────────────────────────────────────────────────────────┐
│ GraphSync / Inventory     Branch: integration @ a1b2c3  Run 024 [Pause]  │
│ [All branches] [Agent] [Blocked] [Search]          [Ask] [Decisions 2]    │
├─────────┬──────────────────────────────────────────────────────────────────┤
│ Board   │ IDENTIFY       BUILD        TEST       OPTIMIZE       DONE      │
│ Arch.   │ ┌──────────┐  ┌──────────┐ ┌─────────┐ ┌─────────┐  ┌────────┐ │
│ Graph   │ │Plan roles│  │Login UI  │ │API tests│ │Query perf│  │Schema  │ │
│ Agents  │ │Queued    │  │A:feat/ui │ │Waiting  │ │Ready     │  │Merged  │ │
│ Branches│ └──────────┘  └──────────┘ └─────────┘ └─────────┘  └────────┘ │
│ Decisions│             │Auth API  │                                      │
│ Verify  │              │B:feat/auth · clarification required             │
│ Bench   │              └──────────┘                    [Task inspector]  │
│ Tools   │                                                                │
├─────────┴──────────────────────────────────────────────────────────────────┤
│ System 1 ready · index fresh · 2 updates pending · SSE connected          │
└────────────────────────────────────────────────────────────────────────────┘
```
Five columns Identify/Build/Test/Optimize/Done. Cards show task ID/title, agent, branch, execution state, integration state, dependencies/blockers, evidence count. Branch-local verified vs merged are different indicators; no invented percentage progress. Filters by branch, agent, stage, state, priority. Inspector: requirement, dependencies, acceptance, branch/base/head, diff summary, reserved paths, context/skill/tool grant, attempts and test evidence. Drag/drop optional, always backend validated and keyboard alternatives. Failed checks return to Build; affected tasks waiting for clarification display question link. Other work continues. Optional dependency graph via React Flow, never replace board default.

## Living Architecture (new primary knowledge projection)
```text
┌──────────────────────────────────────────────────────────────────────────┐
│ Living architecture  [integration @ a1b2c3 ▼]  [Compare branch] [History]│
│ [System | Feature | Code]     [Search component] [Show evidence]         │
├──────────────────────────────────────────┬───────────────────────────────┤
│ [Web UI] → [API] → [Authentication]      │ Authentication                │
│                       ↓                  │ Verifies user credentials,    │
│                    [Database]            │ then issues session token.    │
│                                          │ Current: inferred from source │
│ Feature drilldown → step-by-step flow    │ Failure paths · dependencies  │
│ User → lookup → validate → issue token   │ Sources auth.py:12–48 @ SHA    │
│                                          │ [Open source] [Ask about it]  │
├──────────────────────────────────────────┴───────────────────────────────┤
│ Revision timeline · stale units · unresolved imports · parser coverage   │
└──────────────────────────────────────────────────────────────────────────┘
```
System level: components, boundaries, API/service/data dependencies and short explanations. Feature level: behavior/sequence/data flow and failure branches, inputs/outputs, contracts, reasons and known limitations. Code level: exact files/functions/imports/call candidates and source span. Use React Flow or existing diagram library; render data-driven nodes/edges, not hallucinated Mermaid from every question. Show inferred, verified runtime, proposed, stale, disputed and unresolved labels. Click component → feature → code evidence. Show empty/partial coverage honestly. Export a readable Markdown architecture snapshot with revision and sources; no stale generated docs silently replacing current facts. Branch compare shows added/removed/modified components, behavior, requirements and contract changes; proposals are not main. Historical snapshots remain inspectable if retained. No graph-wide union by default.

## Knowledge Explorer and human Q&A
Cytoscape.js for bounded graph neighborhoods; filters Structural / Semantic / Intentional / Operational, node type, status, snapshot and evidence. Default selected task or feature neighborhood. Legend, search, zoom, fit, expand neighbors, source drawer and history. Evidence includes source note, exact code span/hash, approved decision, structured event or test artifact. Unknown dynamic calls visually distinct. Human Q&A panel accessible from any screen, with branch and optional explicit cross-branch comparison, concise evidence-backed response, revision, uncertainty and source links. If insufficient, show reason and offer source inspection or clarification. SQL tab read-only, limited result table. No mutation hidden behind a question. Change feed shows ingestion → extraction → semantic invalidation → publish → context delivered/ack; distinguish pending vs observed and no proof of understanding.

## Branches and integration workspace
Compact branch table: name, worker, base/head, dirty overlay, ahead/behind, status, target, graph freshness. Git history/commit visualization and diff inspector. Select branch to see its code, facts and worktree. Cross-branch compare with explicit source/target; display overlapping changes and contract mismatches, not claim conflicts absent without checks. Merge queue lists candidate SHA, target expected SHA, check results and approval; conflict repair action creates/reassigns task. Clearly show stale target/reverification and actual integration result. No UI force push or destructive clean by default. User-owned checkout is read-only unless separately authorized.

## Agents and capability inspector
Agent table: assigned task, branch/head, adapter/model, state, elapsed, usage, context and policy version. Inspector tabs: Activity, Context, Capabilities, Workspace, Evidence. Context shows source refs and old/new deltas. Capability tab separates catalog (discovered) from granted (per attempt), loaded (actually exposed to model) and used (actual invocation). Each grant shows scope, side effect category, expiry, policy version, rationale code and usage. Model decision trace shows selected route, candidate count, latency and fallback (no hidden chain-of-thought). Show actual exposed schema/skill count if known, not fictional savings. Request/approve/revoke through backend; policy deny reason visible, never bypass. Skill content preview with version/hash and untrusted-source warning.

Example inspector (fictional): Frontend agent / feat/ui, task Login UI; granted read-code, edit own worktree, Playwright screenshot, React skill; denied production deploy and DB write. Show permission engine reason distinct from JEV recommendation. Capabilities page groups native tools, skills, MCP servers, model adapters and external dependencies; health, pins and credential status (masked). Operator policy editor previews effective scopes, side effects and approval requirements. Confirm changes, show version and audit history. No ability for worker to edit its own ceiling.

## Human decisions and operational triage
Inbox cards show question, why required, affected tasks/branches, evidence, possible options, urgency and scope. Confirm answer or custom requirement; backend validates and creates approved decision, then unblocks only resolved tasks. Show pending, answered, superseded. Do not silently assume ambiguous requirements. Log triage drawer: raw redacted log, typed extraction, route classification, diagnostic task or escalation, actual outcomes. Human can open exact logs with permission. Deduplicate repeated notifications.

## Verification and FactoryBench
Verification: dominant isolated live preview / captured screenshot, desktop/tablet/mobile switch, before/after tied to commit or overlay, build/test checks, raw logs and console/network errors, rerun permitted checks. Different branches have separate previews/ports; merged preview uses exact integration commit. No fake screenshots or pass values.
FactoryBench: B (Gortex+RTK) vs D (GraphSync System 1+2) prominently; C autoregressive-only graph and A conventional optional. Show measured total tokens and accuracy side by side, tokens/correct, payload tokens separately, maintenance overhead, sample counts and variability; System 1 latency/call counts as supporting diagnostics. Warn if accuracy decreases or usage unavailable. Per-case drawer expected/actual answer after run, scope/commit, source evidence, tokens and failures. Freshness timeline compares old/new and unaffected branch; graph vs agent answers separately. Dataset hash, versions, cold/warm, hardware and raw export. Example/fixture mode visibly labeled. No broad quality, concurrency, scaling, KV or MCP efficiency claims.

## Design system and stack
Dark canvas #09090B, panel #18181B, border #27272A, text #F4F4F5; light canvas #F8FAFC, panel #FFFFFF, border #E2E8F0, text #0F172A. Indigo #6366F1 accent; green verified/merged, blue running, amber stale/blocked, red failed/denied, neutral queued. Never rely on color alone. Inter/system sans 13–14 px, JetBrains Mono/system monospace for refs/logs/SQL, headings 16–20 px, 4/8 px spacing, 6–10 px radii. Use shadcn/ui/Tailwind, Next.js App Router + TypeScript, TanStack Query, React Flow, Cytoscape, Recharts, Lucide, Playwright. Local UI state minimal. Components: AppShell, BranchSelector, SnapshotBadge, BoardColumn, TaskCard, TaskInspector, ArchitectureCanvas, EvidenceDrawer, KnowledgeQueryPanel, GrantInspector, PolicyEditor, DecisionInbox, MergeQueue, EventTimeline, ComparisonChart, Empty/ErrorState.

## Acceptance and verification
Canonical backend snapshot then SSE replay; refetch on gaps, handle stale/disconnected, scoped events and permission errors. On branch switch cancel obsolete requests; query keys include project, snapshot and policy/identity where relevant. Sanitize notes/logs/diagrams, separate preview origin. Loading, empty, denied, unavailable and conflict states in every screen; no fake success or inert controls. Playwright actual 1440×900 and 390×844, light/dark, keyboard/focus/contrast, inspect screenshots. Test board actions, two branch views and cross-branch proposal, source drilldown, question/abstention, grant deny/revoke, clarification response, merge conflict, real preview, benchmark results and SSE reconnect. Record screenshot/build SHA. Mobile board horizontally scrollable; primary actions accessible. Fixture data only in labeled dev mode.
