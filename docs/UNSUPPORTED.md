# UNSUPPORTED.md — Non-goals, unverified claims and known gaps

Evidence basis: source at **`0fff769`** (wave 2 integrated on `codex/full-factory-build`, the assigned base SHA) plus handoffs in `docs/TODO.md` at that revision. Local `main` is at `92ba1e1`; the wave 1/2 views documented in [DEMO.md](DEMO.md) are **not** on `main` in this worktree. Nothing here marks a task complete or asserts a measured benefit.

## 1. Explicit non-goals

From `docs/CONTEXT.md` and `docs/TODO.md`:

| Non-goal | Status |
|---|---|
| Measured improvement / superiority benchmark | No measured result. FactoryBench deferred (D12); T40 real-task comparison open |
| Full Gortex clone, general IDE, own inference server | Not built; GraphSync owns its own branch-aware code index only (D06) |
| Hosted KV mutation / context injection | Out of scope (D10); manifests and next-turn delivery only |
| Unrestricted SQL writes | Deliberately denied; see §2 |
| Auto-push / deploy | Deliberately denied; merges require explicit approval, deployment is a manual packaging step |
| Multi-language clone / broader agent providers / deployment scale | Future research, not implemented |
| Concurrent-write, software-quality, scalability, KV or skill/MCP efficiency benchmark | Not run; normal engineering/security tests still required |
| Automatic fallback from sandbox to unrestricted execution | Prohibited by AGENTS.md; fail closed |

## 2. Honest claims and unverified areas

| Claim to avoid | What is actually present / verified | What is not established |
|---|---|---|
| "Live hosted provider call works" | OpenAI-compatible settings/chat wire contract (`docs/CONTRACT_HOSTED.md`), fake-transport backend tests, and an **intercepted** Playwright flow. Gemini and Cloudflare paths have offline transport tests only. | No live Gemini, Cloudflare or OpenAI-compatible request was made; no operator key was supplied. Report health/probe results as configuration checks, not billed or provider-confirmed behavior. |
| "Real Codex worker runs" | Injectable typed execution adapter, dispatch/checks/repair/merge-gating APIs (`backend/app/execution/`), offline `test_execution.py`. | No real Codex process, sandbox session, live cancellation or usage telemetry was exercised. T13/T14 remain open in the backlog. |
| "Full multi-language clone" | Python `ast` plus Tree-sitter JavaScript/TypeScript/TSX; Git history and exact spans; unsupported languages get file-level `unsupported` records and visible coverage gaps. | No Java/C#/Go/Rust/etc. parsing, no LSP resolution, no runtime call-completeness claim. Calls are `observed`, `heuristic` or `unresolved`. |
| "Arbitrary read-only SQL" | Allowlisted project-scoped materialized views (`facts`, `units`, `reviews`, `branches`, `snapshots`, `architecture`), bound filters, `MAX_ROWS=200`, 1 s budget, 262,144-byte response cap. | Raw `statement`, `path`, `ATTACH`, extensions and cross-scope reads are denied before a query is issued (`sql_statement_denied`, `sql_view_denied`, `sql_arbitrary_path`). This is not a general SQL console. |
| "Auto-push/deploy" | Local `factory/edits/` branch creation from an explicitly approved preview; Embarko packaging script. | No worker push, no destructive clean/reset, no automatic deploy. Hosted deployment was performed manually from Embarko's own archive; treat it as an operator action, not a factory capability. |
| "Full System-level runtime proof" | Deterministic parsing, typed extraction, bounded advisory selection with labeled fallback (`backend/app/cognition/`), local Ollama routing/extraction/synthesis behind a provider interface. | No calibrated confidence, no measured latency/cost/quality win, no proof that model routing improves outcomes. A model output remains a candidate, never authorization or proof. |
| "Chat can use any tool" | Only `lookup_symbol`, `symbol_references`, `trace_relationships`, `read_source`, `ask_knowledge`, in process under the selected snapshot; denial reasons are visible. | No shell, arbitrary HTTP, SQL writes, other MCP servers or MCP config expansion from the chatbot. |
| "Capabilities UI reflects live exposure" | Catalog/granted/exposed/used and denial reasons from typed views; browser verification used an intercepted harness. | No audited exposure from a real provider session; if a host exposes a static tool list despite selection, that must be reported rather than claimed as minimal. |
| "Branch compare proves conflict-free merge" | Candidate merge uses expected target SHA, exact approval binding and a separate verification worktree. | Git worktree isolation does not imply conflict-free merges. Stale target and conflict states remain legitimate outcomes. |
| "Fixtures are measured evidence" | Fixture mode is opt-in (`GRAPHSYNC_FIXTURES=1` in development) and labeled. | Never present fixture, intercepted or synthetic results as measurements of the real task or a live provider. |

## 3. Bounded extraction and indexing limits

| Boundary | Source value |
|---|---|
| Semantic projection | `FILE_LIMIT = 64`, `BYTE_LIMIT = 2 MiB`, `PACKET_LIMIT = 8` per revision (`backend/app/knowledge/semantic.py`) |
| Graph publication | `LIMITS = IndexLimits(max_files=256, max_total_bytes=4 MiB, max_records_per_file=256)` (`backend/app/knowledge/graph.py`); default indexer limits are 512 files / 8 MiB / 1000 records per file |
| Observed smoke result | Handoff at `e133d16` returned 800 nodes and 2,000 relationships with `state=partial` at configured caps — a reported observation, not a guarantee |
| Changes timeline | `limit` range 1–200, default 80 (`backend/app/api/knowledge.py`) |
| MCP reads | query ≤120 chars, question ≤512, `limit` 1–25, `depth` 1–3; resource shows first 25 nodes/edges per type |
| Skill sources | 16,384 bytes per `SKILL.md`, 40 entries, 262,144 bytes tree listing, 4,096 walk entries |
| Chat | 1–20 messages, `max_rounds` 1–4 (default 3), at most 8 tool calls |
| Shadow graph sessions | Single unsaved file, versioned generation fences, 15-minute expiry |

The semantic extractor can abstain or paraphrase quotes; the answer pipeline labels that as a fallback and keeps bounded evidence visible. No claim of complete or verified behavior follows from these packets.

## 4. Lazy DDL vs migration-managed schema

- `0fff769` registers additive migrations **001–013** in `backend/app/db/database.py`: `011_operator_settings.sql`, `012_facts.sql`, `013_context_manifests.sql` are added beyond the 010 baseline on `main` at `92ba1e1`.
- The wave 2 handoff states that manifest tables were **promoted from lazy DDL to additive migration 013**. Treat that as a recorded change on the wave branch, not as proof that every consumer and test ran against the migration-managed path on `main`.
- Any shared contract, migration registry, generated API types (`frontend/lib/api.generated.ts`), proxy and main wiring is lead-owned; worker edits to them are out of scope and require integration review.
- Verification of migration ordering/fresh-database behavior on the final integrated revision is still an open integration item.

## 5. Known gaps from handoffs and backlog

The following are recorded as open at `0fff769`; do not describe them as done:

- Gate 1: T13 (real Codex adapter/sandbox), T14 (dispatch/reconciliation with two real workers), T19 (branch/worktree integration UI).
- Gate 2: T22 full four-layer effective graph, T23 hybrid retrieval with optional cross-branch fact comparison and grant-bound MCP retrieval, T24 SQL UI against live backend, T25 manifest delivery/ACK with real workers, T26 full System projection and branch-diff visualization, T29 dirty-overlay capture and automatic publication.
- Gate 3: T34 broader capability catalog, T37 policy prefilter with audited host exposure, T38 log triage/clarification in a live worker run, T39 live grant inspector, T30/T31/T32/T33 real build/test/preview/repair and workforce evidence.
- Gate 4/5: T40 one real-task comparison, T50 end-to-end walkthrough, T51 independent security/recovery/screenshot audit, T52 delivery evidence. Wave handoffs claim tests passed; the TODO checkboxes for these tasks were not updated at `0fff769`.
- Environment limits: no hosted credentials, no live Cloudflare or Gemini request, no non-loopback hosted base URL exercised, full Playwright suite previously blocked by an existing `next dev` server holding the `.next` lock (not force-killed).
- Evidence artifacts are gitignored local files in worktrees (`.graphsync/evidence/...`), not revision-linked commits; a final integration pass should re-capture them against the integrated revision.

## 6. Security boundaries that remain assumptions

- The local API relies on a server-held operator token and same-origin proxy checks; the hosted app's Private/Public setting is the only access gate on Embarko. A Public app gives anyone with the URL full workspace access.
- The T18 gateway is verified for the local read-only profile only (default deny, revocation, expiry, denied shell/MCP/write effects). Unsupported worker hosts stay disabled; no external host enforcement was proven.
- Secrets are masked before model input where patterns are known; unknown credential formats still require the local default. Raw evidence stays under permission; no secret is committed or returned to the browser.
