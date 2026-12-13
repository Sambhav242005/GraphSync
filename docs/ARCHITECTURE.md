# ARCHITECTURE.md — Branch-aware cognitive software factory v2

## 1. Runtime boundaries
Modular monolith (Python/FastAPI/Pydantic) with ports/adapters, deterministic DAG scheduling, shared blackboard graph, transactional outbox and SSE. Next.js App Router is presentation; SQLite WAL is canonical factory storage. Isolated worker processes/worktrees and optional containers; model endpoints are external adapters. No Kafka/Redis/Neo4j/microservices needed initially.

```mermaid
flowchart TD
 H[Human] --> UI[Next.js board and living architecture]
 UI --> API[FastAPI scoped API]
 API --> S[Task DAG scheduler]
 API --> Q[Knowledge retrieval and Q&A]
 S --> R[System 1 capability router]
 R --> P[Deterministic policy engine]
 P --> M[Task capability manifest]
 M --> W[System 2 coding worker]
 W --> G[Scoped tool gateway]
 G --> X[Branch worktree and native tools]
 G --> MCP[MCP SDK and scoped servers]
 W --> N[Notes and handoffs]
 X --> I[Git, AST, Tree-sitter, logs]
 N --> I
 I --> E[System 1 extraction and triage]
 E --> K[Four-layer graph and evidence store]
 I --> K
 K --> Q
 K --> C[Versioned context manager]
 C --> W
 K --> D[Semantic synthesis when required]
 D --> K
 E --> A[Human clarification inbox]
 A --> UI
 X --> V[Candidate merge and verification]
 V --> I
 K --> DB[(SQLite and durable events)]
 S --> DB
 P --> DB
 DB --> API
```
All model outputs are data. Policy and state transitions are code. Models do not have database writes or credentials. System 1 and extraction are not required to share a model or inference runtime.

## 2. Repository layout
```text
graphsync/
  AGENTS.md README.md
  docs/
    CONTEXT.md SPEC.md ARCHITECTURE.md DESIGN.md TODO.md PLAN.md
  backend/
    pyproject.toml
    app/
      main.py
      api/                  # scoped routes, auth, errors
      contracts/            # Pydantic domain/API/event models
      db/                   # migrations, unit of work, repositories
      projects/
      scheduler/            # tasks, DAG, dispatch, attempts
      agents/               # session adapters, budgets, lifecycle
      workspace/            # refs, worktrees, reservations, merge gate
      ingestion/            # AST, tree-sitter, Git, fs, logs
      cognition/            # decision, extraction, synthesis, routing ports
      knowledge/            # structural, semantic, intentional, operational, retrieval
      context/              # manifests, subscriptions, invalidation
      capabilities/         # catalog, policy, grants, enforcement gateway
      notifications/        # clarification and deduplication
      integrations/         # rtk, models, mcp, skills
      verification/         # builds/tests/preview/artifacts
      telemetry/            # outbox/SSE/model usage
    tests/
  frontend/
    app/ components/ lib/ tests/
    features/               # board, agents, architecture, knowledge, branches,
                            # decisions, capabilities, verification
  scripts/ dependencies.lock.yaml THIRD_PARTY_NOTICES.md .env.example
```
Lead owns contracts and migrations; modules communicate via typed ports, not each other's private tables. No shared mutable state in UI. Python 3.12+ proposed, uv; Next.js/TypeScript/Bun. Pin actual compatible versions at setup.

## 3. Persistence and identity
SQLite local disk, WAL, foreign keys, bounded busy timeout, migrations, one logical writer. UUIDs, UTC timestamps. project_id on scoped rows or enforced FK. Monotonic project event sequence separate from Git SHA and graph generation. Canonicalize repo identity and relative paths; never use branch names alone as version identifiers.

| Table | Key fields / invariants |
|---|---|
| projects | id, repo_root, integration_ref, goal, policy_version, settings_ref |
| runs | id, project_id, status, budgets, timestamps |
| tasks / task_dependencies | task id, project, stage, execution state, integration_state, owner, target_ref, acceptance, version, blocker; DAG unique edges |
| attempts / agents | task/run/agent IDs, session, worktree, status, provider/model, context/grant IDs, usage |
| refs | project_id, full_ref, observed_head_sha, state, observed_at; ref moves recorded |
| worktrees | id, project, branch_ref, path, base_sha, head_sha, overlay_hash, overlay_generation, owner, state |
| merge_candidates | id, source_sha, target_ref, expected_target_sha, candidate_sha, checks, approval, state |
| reservations | project, branch_or_integration_scope, normalized logical path, attempt, expires_at, fencing_token; atomic overlap checks |
| snapshots | id, project, commit_sha, optional worktree_id/overlay_hash/generation, graph_generation, completeness/status; immutable content identity |
| notes | id, project, author/task, snapshot_id, scope, text, content_hash, evidence IDs, extraction state; append-only |
| evidence | id, project, snapshot_id/scope, kind, path/symbol/span, hash, artifact/note ref, source revision |
| entities | id, project, kind, canonical_key; stable logical ID, not versioned content itself |
| graph_records | id, project, snapshot_id or explicit project-wide decision scope, layer, subject, predicate, object, evidence_ids, status, confidence?, revision, supersedes_id; immutable versions |
| semantic_units | id, snapshot_id, feature, summary/flow JSON, evidence/dependency hashes, model version, state |
| reverse_dependencies | scope, evidence_or_symbol_id, dependent_record_or_unit_id |
| context_manifests | id, attempt, snapshot, graph revision, evidence refs, content hash, token_estimate, state |
| subscriptions | attempt, relevant entity/path/task, scope, delivered/ack revisions |
| capability_catalog | id, kind, version, compact metadata, schema/content hash, credential_ref, side_effect_class, health |
| policies | project, version, operator/role/task/provider limits, allow/deny rules, approval refs |
| grants | id, project, attempt, scope, policy_version, allowed capability IDs, argument constraints, expiry, state |
| tool_audit | request_id, grant, attempt, capability, decision, redacted args metadata, outcome, timestamps |
| clarifications | id, scope, dedup key, source/evidence, affected tasks, options, state, answer, approval |
| artifacts | id, project, snapshot/commit, task, kind, safe path, hash, created_at |
| events | seq, project, run, kind, branch/ref/snapshot, actor, payload, timestamp; durable outbox |
| usage | call_id, provider, model, category, input/output, cached_input_subset, count_source, duration, local resource telemetry? |

Use evidence states proposed/observed/verified/disputed/superseded/retracted; validity and freshness separate. A verified approved decision is not verified implementation. A project-wide decision is shared only if authorized and explicitly scoped; code, operational status and unmerged claims are scoped to snapshots. Use content-addressed dedup and base+delta materialization or full small snapshots initially. Do not copy entire graph per edit if avoidable; prove correctness first. Snapshot queries must resolve effective records including deletions/tombstones and historical branch commits. Never union all branch facts by default.

## 4. Branch execution and integration
1. Discover refs and existing worktrees via Git, identify dirty user worktrees. Never modify or clean user's checkout. Pick integration ref explicitly. Use `git worktree add -b <unique-ref> <isolated-path> <base-sha>` (argument vector, validate names/paths). Unique attempt branch `factory/<run>/<task>/<attempt>` is proposed default. Existing branch can be adopted only if not checked out elsewhere and ownership approved.
2. Worker writable root is its own worktree; no writable common Git metadata/other roots via worker shell. Trusted Git gateway manages commit/ref operations. Sandbox untrusted execution and credentials; worktree alone is not a security boundary. Branch-specific logical reservations prevent accidental same-worktree edits; explicit cross-branch contract reservations coordinate shared interfaces only. Cross-branch same-file changes are permitted; merge detects conflicts.
3. Observe head and dirty overlay changes; hash affected content, assign monotonic overlay generation. Index from stable snapshot/captured bytes; discard stale job results if content changed. Branch A publishes proposal/contract change with evidence; B sees it as cross-branch evidence if authorized/subscribed, not as B's local code. Dependent task can wait for integration or explicitly target A's commit.
4. Commit using trusted gateway. Queue immutable source SHA and target expected SHA; build candidate in separate temporary integration worktree. Check diff/reservations/permissions, conflict detection and tests. If conflict or stale target, block/replan/rebase only the worker's authorized branch (no destructive automation). Recreate candidate and rerun checks after target move. Approval bound to exact candidate/source/target hashes.
5. Publish via compare-and-swap ref update (e.g. trusted `git update-ref` expected-old SHA) only on factory-owned integration ref not checked out in a human worktree; otherwise use explicit safe merge/PR workflow and verify final ref. Serialize updates; never force push. On success, reindex merged commit, validate derived facts/evidence, reconcile dependent branches; do not promote unmerged facts blindly. Failed candidate does not modify integration. Cleanup only factory-owned worktrees after recording artifacts and ensuring no unsaved changes; retain branch history as policy requires.
6. Restart reconcile refs/worktrees/leases, mark ambiguous sessions unknown; never blindly repeat external side effects. Preview uses a separate revision-specific build, origin and port. Show local versus merged completion separately.

## 5. Knowledge pipeline
- Deterministic ingestion: walk allowlisted tracked files (exclude secrets, generated/vendor dirs and ignored files by default); Python `ast`, Tree-sitter TS/JS; optional LSP resolves types/references. Index file paths, definitions, imports, call candidates, routes and test refs with exact spans and parser version. Git creation/modification is observed history (renames/shallow history can be ambiguous). Label heuristic edges and unresolved dynamic calls; no claim of runtime call completeness. Parse changed files and invalidate dependent edges on import/signature change; fall back to bounded reindex if uncertain. Unsupported languages get file-level records and visible coverage gaps.
- Typed extraction: structured notes/events bypass model where possible. Free text passes extraction adapter with bounded schema, allowed types, source excerpt, redaction; store candidates with exact source span/evidence. Validate value/type/span, scope, cardinality, evidence existence. Do not accept fabricated references or convert note into verified code fact. Unresolved/disputed facts retain provenance. Idempotency key includes source hash, snapshot, schema/model version.
- Semantic synthesis: use deterministic graph templates first, then bounded autoregressive synthesis for genuinely open-ended behavior; System 1 can select evidence and classify units, not invent explanations. Store readable title/summary, stepwise flow, inputs/outputs, failure paths, related symbols, source refs and uncertainty. Reverse dependencies on exact hashes; changes mark units stale before replacement, not silently current. Reuse same unit for humans/agents; never regenerate on every question. Distinguish observed runtime tests from static inference.
- Intent: approved decisions and explicit human/agent notes; proposals remain separate. Operational: tasks, log/error events, builds, clarification. Parse logs deterministically when structured; extractor finds fields in free text; decision router selects diagnostic path. Deduplicate repeated errors, enforce cooldown/budget, redact sensitive log content, preserve raw evidence under access controls.
- Retrieval: resolve authorized project/ref/commit/overlay; FTS5 lexical + entity match, bounded graph expansion, optional embedding search, exact source fallback. Rank by relevance/currentness/evidence. JEV routes to SQL, structural, semantic, intent, operations or source; cross-branch only when explicit and allowed. Return compact agent records or human-readable summary/diagram with same evidence IDs. Template simple answers; autoregressive answer only when needed. Answer payload `{answer, snapshot_id, graph_revision, sources[], conflicts[], insufficient_evidence, usage?}`. SQL restricted to project-scoped read-only materialized views or safe per-scope DB, authorizer, row/time/size bounds; no writes, attach, extensions, arbitrary filesystem paths. Cache keyed by identity/policy/snapshot/query; never return stale/unauthorized cached response.
- Context: subscribe by task/entity/path + branch; publish affected fact deltas and tombstones via outbox. Invalidate dependent context on changes/merge/revocation. Deliver at next supported safe turn; adapter receipt distinct from ACK and correctness. If adapter cannot inject live, refresh next turn/session and warn. Do not mutate hosted KV. Recheck base, source and policy at merge.

## 6. Cognitive and capability contracts
Python Protocol ports (lead freezes exact types):
```python
class DecisionModel(Protocol):
    def select(self, request: DecisionRequest) -> DecisionResult: ...
class ExtractionModel(Protocol):
    def extract(self, request: ExtractionRequest) -> list[FactCandidate]: ...
class SynthesisModel(Protocol):
    def synthesize(self, request: SynthesisRequest) -> SemanticUnit: ...
class CapabilityRouter(Protocol):
    def recommend(self, task: TaskContext, candidates: list[CapabilityMeta]) -> Selection: ...
class PolicyEngine(Protocol):
    def issue(self, selection: Selection, identity: AttemptIdentity) -> Grant: ...
    def authorize(self, request: ToolRequest, identity: AttemptIdentity) -> Authorization: ...
class AgentAdapter(Protocol):
    def start(self, assignment: Assignment, context: ContextManifest, grant: CapabilityManifest) -> SessionRef: ...
    def deliver_context(self, session: SessionRef, context: ContextManifest) -> DeliveryReceipt: ...
```
Also async events/cancel, supported capability refresh, usage, sandbox runner, indexer and verifier ports. Names above are design contracts, not claims about JEV or Codex APIs. Probe model support; bounded choices/ranking over allowlisted candidates, partition large catalog using deterministic tags/FTS first. If model supports only fixed labels, map labels to deterministic candidate filters. Unknown ID, malformed output, unavailable model or low confidence → safe rules or abstain/escalate, never grant all. Confidence thresholds configurable and not calibrated unless tested. No autoregressive generation required for routine supported classification; extraction/synthesis fallback labeled.

Capability selection algorithm:
1. Catalog from existing MCP SDK, native tool registry and trusted versioned skills. Store compact purpose, tags, effect class, input-schema hash, required scopes, version/health; secret refs server-only. Treat descriptions/instructions as untrusted; review installed skills, hash and pin them.
2. Deterministic prefilter by operator policy, project, role, task, branch/resource, provider/sandbox capability and side-effect restrictions. Deny overrides allow. Send only compact metadata and minimum redacted task context to JEV. It proposes IDs and optional reason codes. Selection is recommendation, never permission.
3. Validate proposed IDs; intersect with current policy and required minimum scopes; issue expiring, attempt-bound grant and manifest. Load full schemas/instructions only for chosen IDs. If host exposes a large static tool list despite selection, report actual schema exposure; use a scoped proxy/agent configuration or one dispatch tool where supported. Skills are text, not credentials/authority.
4. Authenticate every invocation using unforgeable attempt identity (not model-supplied ID). Check latest policy version, grant validity/expiry, capability ID, tool schema, arguments, allowed paths/URLs, resource scope and rate/budget. Resolve paths canonically, guard symlink traversal; use explicit argv/sandbox for commands, no unrestricted shell bypass. External MCP calls route through gateway; only server-held scoped credentials. Restrict direct network/host sockets and unapproved MCP config. Never expose privileged Git metadata to worker. Audit decision and redacted result; preserve raw logs only under access controls.
5. Additional capability requested → reevaluate and issue narrower/new grant if allowed; human approval for eligible expansion, never bypass hard deny. Revocation/expiry checked on every call; invalidate caches and notify session. In-flight calls may already have side effects; cancel where possible, log accurately. If provider cannot enforce gateway/sandbox, disable privileged capability or block real execution. Do not promise permission control for uncontrolled external sessions.

Example: frontend task selects read-code, own-worktree edit, frontend skill and browser screenshot; database mutation, production deploy and other-worktree write are denied even if JEV recommends them. Test worker gets scoped test commands/browser read and test edit path, not deployment. A clarification request has evidence, affected tasks, options and scope; human approval updates intent, scheduler resumes only resolved dependencies.

## 7. API and event contracts (proposed v1)
All project routes scoped/authenticated; optimistic expected_version, idempotency keys, structured errors `{code,message,details?,retryable}`. API prefix `/api/v1`; Pydantic → OpenAPI → generated TS types. Browser same-origin authenticated proxy; secrets never JS. Use branch/ref + immutable snapshot in requests and responses.

| Method/path | Purpose |
|---|---|
| GET /health; GET/POST /projects | Health and project setup |
| GET/POST /projects/{p}/plans; POST /projects/{p}/runs | Draft/approve/execute with explicit action |
| GET/POST /projects/{p}/tasks; PATCH /projects/{p}/tasks/{t}; POST /projects/{p}/tasks/{t}/actions | Board, dependencies, valid transitions |
| GET /projects/{p}/agents; POST /projects/{p}/agents/{a}/actions | Lifecycle/status |
| GET /projects/{p}/branches; GET /projects/{p}/worktrees; GET /projects/{p}/workspace/diff | Heads, scoped diffs and overlays |
| POST /projects/{p}/worktrees; POST /projects/{p}/reservations | Scoped create/acquire/renew/release |
| GET/POST /projects/{p}/merges; POST /projects/{p}/merges/{m}/actions | Candidate, approval, checked integration |
| POST /projects/{p}/notes | Idempotent evidence ingest |
| GET /projects/{p}/knowledge/graph; GET /projects/{p}/knowledge/facts/{f} | Scoped graph and evidence history |
| GET /projects/{p}/architecture | System/feature/code projection for snapshot |
| POST /projects/{p}/knowledge/query; POST /projects/{p}/knowledge/sql | Human/agent read-only retrieval |
| GET /projects/{p}/context/{a}; POST /projects/{p}/context/{a}/ack | Manifest delivery state |
| GET /projects/{p}/capabilities; GET/PUT /projects/{p}/policies | Catalog + operator policy revision |
| POST /projects/{p}/agents/{a}/capabilities/request; GET /projects/{p}/agents/{a}/grants; POST /projects/{p}/grants/{g}/revoke | Select/approve/revoke bounded grants |
| POST /internal/tools/invoke | Attempt-authenticated gateway only |
| GET /projects/{p}/clarifications; POST /projects/{p}/clarifications/{c}/answer | Inbox + approved decision |
| GET /projects/{p}/verification; GET /projects/{p}/artifacts/{id} | Actual tests and safe artifacts |
| GET /projects/{p}/integrations | Integration health |
| GET /projects/{p}/events | SSE snapshot/replay after Last-Event-ID |

Example event:
```json
{"seq":42,"project_id":"p1","kind":"knowledge.fact.changed","ref":"refs/heads/feat/auth","snapshot_id":"snap-18","graph_revision":8,"actor_id":"backend-01","payload":{"fact_id":"f12","supersedes_id":"f09","affected_attempts":["a3"],"visibility":"branch_local","evidence_ref":"note-17"}}
```
Event kinds: task.changed, agent.state.changed, branch.head.changed, worktree.overlay.changed, reservation.changed, merge.candidate.changed, merge.published, note.created, graph.index.changed, knowledge.fact.changed, knowledge.extraction.failed, semantic.invalidated, context.invalidated/delivered/ack, capability.selected/granted/denied/revoked, tool.invoked, clarification.created/answered, verification.completed, usage.recorded, integration.health.changed. Atomic domain mutation + outbox; SSE dedup by sequence, snapshot on gap, scoped stream (no cross-project leaks). UI shows disconnected/stale.

## 8. Dependencies and verification
Use RTK only for supported command wrappers. Retain raw test artifacts and avoid duplicating side effects. Pin releases, checksums, and licenses. Verify model interfaces, licensing, and runtime on install and expose adapter health. Use Git and established parsing libraries for GraphSync's own graph. Enforce network and volume scope at the sandbox, keep credentials server-side, and serve previews on a separate origin with safe artifact resolution. Keep provider secrets out of notes, logs, and worker environments unless policy permits a required, narrowly scoped credential.

Use the Gemini SDK through a backend adapter with a server-only key, a hard request budget checked before dispatch, bounded input and output, and no retries on rate or quota errors. Run routine tests offline. Preserve normal tests for branch isolation, merge conflicts, evidence scope, stale graph, policy enforcement, clarification, event replay and adapter failure. Retain release checks with revision-linked verification evidence.

### Local proposal review (T13.1)

A local operator can request one proposal from a loopback Ollama model. The command resolves the approved run and exact integration snapshot, then selects one editable definition from an explicitly planned module. The model receives the title, acceptance criteria and selected excerpt. It has no tools, workspace mounts or approval channel. The graph preview service validates the returned replacement.

The checker receives only the candidate module and an unchanged sibling test from the approved paths. It runs in a disposable offline Linux container. The task log records the proposal hash, base revision, image ID, input hashes and exit code. This observation describes a two-file check. It cannot satisfy the full integration gate. The operator can approve the exact passing preview for local branch creation through the existing edit service. The command leaves scheduler state untouched and is unavailable over HTTP.

### Durable local dispatch and integration (T14.1)

The local dispatcher uses scheduler reservations with provider and model metadata, project-scoped SQLite records and a process lock per task. The default proposal command remains stateless with respect to scheduling. A dispatch can select two ready tasks. Each request receives no tools and only the selected definition plus bounded task text. An optional repair consumes a separate reservation and includes the failed replacement. No model output confers permission to commit or merge.

Migration 009 adds immutable proposal, output and candidate associations. A paused attempt can be reviewed after restart. A completed local attempt retains the input snapshot and separately links its reviewed output to the exact committed snapshot. Verification of the original input or a different output is rejected. Observation of a passing sibling test remains insufficient for integration.

The standalone runner resolves the same Node image digest as the project runner. It checks local availability first and can pull that exact public digest with a temporary empty Docker client configuration. Only an offline, non-root container identified by immutable image ID receives the test input. The standalone suite runner admits a small flat repository, reads immutable Git objects and supplies validated filenames and text to a network-disabled container over stdin. It mounts no host directory. It records the exact tested revision, image and suite hashes, test list and command result. Scheduler verification and merge verification consume separate reports. The existing merge queue checks the source, expected target and candidate identities and only conditionally updates a factory-owned local ref after explicit approval. An interrupted publication is reconciled against its own candidate. The local runner has no browser route and no ambient grant for a model to use Git, the host shell or the network.

### Per-task proposal harnesses (T13.2)

New tasks and task drafts default to Codex. Previously saved plans that predate harness selection retain their original local-only provider, and an explicit stored selection is preserved. New board selections offer Codex for repository work and Ollama for legacy single-file tasks. OpenCode remains deferred and visible only on previously configured tasks. Migration 010 stores the harness on each task and pins existing non-integration target refs at run creation. The set_harness action validates project, snapshot, ref, SHA, task version, coding stage and absence of a live reservation. SQLite persists the new selection together with a task.changed event. A reservation fixes provider and model on the attempt. Old direct-Ollama attempts keep their original provider ID. A missing pin or moved ref blocks dispatch.

ProposalHarness maps allowlisted IDs to bounded text proposals. Account adapters invoke native clients with fixed arguments in temporary directories under the signed-in user. Codex ignores user configuration, uses read-only mode and disables execution and integrations. OpenCode runs standalone with an isolated config and verified wildcard denial. This trusts the installed clients with their own account sessions. The model receives a bounded task and definition. Only a validated replacement reaches the local preview service. Docker still isolates test execution. Ollama is a separate explicit option.

The authenticated loopback POST /api/v1/projects/{project_id}/tasks/{task_id}/harness accepts options, run, review, approve and reject commands. The server checks the board revision, task version and selected harness. Dispatch rechecks the pinned scope under the task lock. Only a planned definition and sibling test can be selected. A checked proposal pauses the attempt. Review revalidates its evidence. Approval and rejection bind to the stored attempt and preview hash. Only approval creates a new branch. Hosted proxies and hosted backends deny these commands. Native sessions are independent of the long-lived AgentAdapter protocol.

To add a provider, implement ProposalHarness, extend the typed harness IDs and database constraint in a migration, register the adapter, regenerate frontend types, add its card label and test selection, containment and unavailable behavior. Never accept executable paths or command arguments from the browser.


### Repository execution and board chat

The local authenticated task harness endpoint also accepts repository, recover and output commands. Repository mode is a separate human-selected Codex scope over eligible regular files at the pinned commit. It is disabled for custom capability policies. A scheduler reservation precedes the FastAPI background job. The per-task lock guards work, reconciliation and publication. The worker validates task, run, revision and policy between turns. The local worker pool starts after reconciliation and stops accepting work on shutdown. Recovery does not replay Git publication. An interrupted model turn can require another request on the same thread.

Migration 011 adds project-scoped worker_queue and worker_checkpoints. Local POST /api/v1/projects/{project_id}/workers supports inspect, schedule and clear. A revision hash binds the reviewed task versions and ticket identities. Explicit scope expansion is required to include other branches. Each ticket is single-use and valid for 24 hours. Task mutations other than dependency readiness remove the ticket. The existing reservation transaction validates the ticket and the two-worker workspace limit. A local polling loop hands eligible work to an executor and honors branch pins. Two independent tasks can share a managed input commit. Scheduling waits during proposal review or a pending branch integration. Blocked conflicts leave room for repair tasks. Policy, approval and merge checks remain separate. No hosted pool is started.

A repository attempt persists a checkpoint before each native turn, when its ID arrives, on dynamic reads and after completion. State includes the exact attempt and snapshot, model, account fingerprint, thread and turn IDs, pending response, bounded candidate edits, routing history, feedback, skill pins, requested paths, read and retry counters. On startup or connection loss the worker rechecks the attempt and source scope under the dispatch lock. It resumes only that thread, validates the latest turn, and consumes an existing completed answer or continues interrupted work. Two reconnects and the original deadline bound recovery. Canceling clears recovery state. Terminal and review transitions clear the checkpoint in the scheduler transaction. Native provider history has a separate lifecycle.

System 1 uses DecisionSelector on the local board. Each chat, initial attempt and repair permits one independent structured choice from the signed-in account. The classifier has no tools and uses a separate low-effort model selected from the installed client's catalog. Missing, substituted or incompatible models, abstentions and invalid choices use local rules. The worker still validates every source request and applies existing path, policy and commit checks. The selected harness and human approvals remain authoritative.

The request includes a short purpose, up to 32 eligible skill labels and up to 48 prefiltered task labels or file paths. Candidate IDs are local to the decision. The controller verifies the route, group sizes, IDs and uniqueness. Relevant skills are opened by content hash after selection and revalidated between worker turns and on dynamic reads. The first turn supplies the inventory and skill bodies. Later turns reuse the thread and send new paths, requested source and filtered feedback. ChatResult.routing and HarnessResult.routing expose decision metadata. Repository evidence binds the decision history to the checked candidate, including independently reported provider token totals when available. Earlier reviews have no routing records.

The native client runs Codex App Server over stdio in a temporary directory. GraphSync checks the effective configuration and the ChatGPT account before opening a read-only thread with no environments. Repository sessions are persistent. Routing and chat are ephemeral. It disables configured MCP servers individually and refuses sessions with unexpected capabilities. The tool dispatcher routes only read_source requests tied to the current thread and turn. Each read validates the active attempt, policy, revision, skill pins and path against the current filtered candidate. The limit is 24 dynamic reads per attempt. Edits use structured turn output and checks remain under the controller. No raw provider events enter the browser.

Each repository attempt keeps one thread through repairs. The attempt records the thread ID on exit. The local process registers cancellation by project, task and running version before scheduling. Session reads poll for stop signals. The worker releases its session and seals cancellation before saving a proposal. Docker steps can finish first. Only the worker records canceled. Review includes the coding model and provider-reported total for the final turn when available. Tab session storage restores at most twelve accepted messages for the same project and snapshot. It never restores executable actions. The hashed review includes turn and source read counts. Older reviews omit these statistics. Chat uses a separate ephemeral thread per request with bounded conversation history and no repository tools. The selected task's status or check summary comes from the existing output or review service. Create and run invokes the normal plan approval, start and repository endpoints with the returned task version. If launch fails after creation the card remains available for inspection.

The controller lists committed paths through GitSource, filters protected or sensitive files, ranks by planned paths and task terms, and supplies bounded text to the native signed-in Codex client. A turn can request more eligible context or propose exact replacements and additions. The controller accepts at most nine turns with four corrections, 24 changed files and no shell command fields. It checks supported grammars and runs isolated test suites. The repository check record stores hashes, selected skill pins, test paths, image and suite evidence. For provider codex-repository, LocalProposal.replacement stores the serialized file map, source_id references the same check evidence as evidence_id, and preview_hash covers the manifest. Existing single-definition records keep their format.

Approval revalidates the manifest and prepares a scratch Git index with mode and blob checks. One ref transaction verifies the base and creates the new review ref. Post-commit verification uses the reviewed file hashes and the committed tests. Missing executable checks prevent a passing repository proposal. Completed execution and integration status remain independent.

Local registration and import accept optional managed_integration. This creates an unused factory/integration ref with a Git create-only update at the selected commit. Local harness commands verify, candidate and merge bind to the latest approved Codex repository attempt and expected task version. Approval binds to the candidate ID and SHA plus the selected target revision. The merge service checks source, target, diff, verification evidence and ref ownership. Only the confirmed publication advances the dedicated branch. Output remains readable by task on the target branch after it advances. A new Codex attempt on a dedicated target may use the selected later commit only if recorded approved publications connect it to the plan input. Its reservation pins that exact snapshot. Publication checks for other queued, running or paused repository attempts on the target in the same transaction that claims the ref update. A reservation rejects an input already being advanced. An approved review branch whose target advances through recorded publications can request a new candidate after the task intent and branch history are checked. Earlier candidates are marked stale on refresh. Every new candidate must pass the exact checked diff and combined build inputs, followed by explicit approval. Conflicts or new requirements block integration. Startup observes abandoned local attempts under their exclusive lock. It restores completed review evidence or fails interrupted work, then reconciles interrupted publications from the candidate state and Git without replaying an approval or write.

POST /api/v1/projects/{project_id}/chat returns a bounded reply plus at most one proposed operation on the selected branch. The endpoint has no mutation path. A user confirmation invokes the standard plan, scheduler or repository service. With repository=true, chat indexes the committed graph and isolates the last question from board actions, prior history and skills. Local search and one-hop expansion supply candidates to the source router. At most four eligible, hash-verified excerpts of at most 4096 bytes each support an answer. The service resolves returned indices to typed citations. Empty evidence or invalid references produce an explicit unknown. Ordinary chat and repository execution include eligible reviewed skill text from SkillService as advisory input. Selection, loading and model compliance are separate observations.


### Native worker grants

A trusted Codex repository start authorizes one bounded worker on the selected committed revision. Project permissions are versioned restrictions under the repository limit in an operator-approved policy. Generic rules remain unsupported for repository mode. The operator may disable repository access, skills or additional reads, shorten the run deadline or reduce the read count. Updates require no open repository attempts, invalidate pending queue tickets and never enable host writes, remote operations, direct MCP or a worker shell. The project permission endpoint is local only.

Each attempt receives one grant scoped by its project, task, attempt and snapshot, with a random bearer held only by the worker process. The existing grant, credential digest and audit tables store selection reason, granted capabilities, skill hashes, limits, first accepted turn and read decisions. No file contents, credentials or tool arguments enter the audit. Repository context means the controller supplies eligible bounded excerpts. Requests for extra paths in structured replies and the optional native read_source schema share one limit. Exposed means submitted to an accepted turn. It does not establish model compliance. On recovery the same grant and deadline apply, a new bearer replaces the old one, and no new access can be issued. Revocation takes effect at the next check. A running step may finish. A paused question loses the ability to resume. A checkpoint from an older release without a matching grant fails closed and requires retry.

### Operator clarification

A repository turn can return one requirements question instead of edits or reads. The scheduler atomically pauses the exact attempt, saves the question and releases capacity. The board reads it through the restricted harness output endpoint. Answer and dismissal require a current task version and matching paused attempt. Answer additionally requires the original snapshot, an active run, valid policy, time remaining and available capacity. A decision record scoped to the attempt and snapshot is written in the same transaction as the transition to running. Only its evidence ID enters the task event. Its text clarifies this attempt and provides no additional capabilities or standing project authority. The next worker turn resumes the native thread without replaying the question. Unanswered questions expire against the original attempt deadline.

### Project checks and repair

The local Codex worker discovers npm and Python package roots from pinned Git blobs. SetupBlocked stops unsupported manifests or infrastructure failures. Docker builds a content-addressed dependency image using the trusted runner definition and validated metadata only. Install operations disable project lifecycle scripts and Python source builds. The build context contains no checkout. BuildKit and local images cache dependency data. A new unprivileged network-disabled container receives committed build files and the candidate through stdin. Each candidate receives a fresh container. No repository checkout, Docker socket or account credentials are mounted.

Builds precede suites. Nonzero exits become CheckFailed observations with bounded redacted diagnostics for the next Codex turn. Failed candidates and check outcomes are recorded as attempt-scoped evidence. Corrections use the prior working files. Manifests, locks and existing recognized tests remain protected. Running phase text is process-local and exposed through the scoped output command. Durable review evidence contains the exact commands, image, durations, output hashes, repair count and a full input fingerprint. Release verification compares the approved commit's build snapshot to that fingerprint. Changed inputs require new checks on the exact committed revision. Standalone suites also get fresh checks for branch and merge verification.

### Intent and operations on the product branch

POST /api/v1/projects/{project_id}/knowledge/graph/facts resolves the current committed snapshot, including only its own operational records and requirements plus explicitly shared project decisions. Reading processes up to eight local extraction jobs. Structured note candidates stay separate from facts. POST /knowledge/graph/decide on the same project records a single authenticated operator decision or retraction. Its original proposal remains immutable. A distinct approval and evidence hash are attached to the change event. Revision scope is the default. A second write to the same normalized topic and scope must name the latest record, including after a retraction. Conflicting active revision and project decisions are disputed until reconciled. The revision digest covers immutable fact IDs, excluding unapproved candidates.

Approved task criteria are evidence of a requirement at the pinned input. An answer belongs to the answering attempt. Check records describe the observed candidate at that input, with links to the underlying check and repair reports. They make no claim that the candidate is integrated. None of these records grants permissions.

### Living architecture and history on the product branch

POST /api/v1/projects/{project_id}/knowledge/graph/architecture requires the current branch identity and optionally a previously indexed snapshot ID on that branch in as_of. An optional compare object must name another live snapshot explicitly. The response distinguishes added and removed paths, changed content, unchanged content affected by dependencies and unchanged units. It never imports facts from the comparison branch. History follows the last 30 indexing events. POST /knowledge/graph/citation on the same project reads a hash-checked, redacted source span for the selected revision. All such citations are read-only. Ordinary edit routes still require the live branch head.

The local parser version, Git object ID, path, language and size fence reuse of a bounded cache of structural observations per project and ref. No raw source is cached. Semantic units store inferred inputs, outputs, steps and explicit exceptions from Python AST and JavaScript or TypeScript Tree-sitter. Their digests cover the algorithm version, the file, represented symbols and edges, and the transitive closure of resolved local imports. The reverse input table supports targeted invalidation. The structural publication transaction invalidates affected units, including deleted paths. Reuse always binds citations to the new revision. Partial indexes and unresolved calls remain visible. Inference does not establish runtime behavior.

### Worker context on the product branch

Each authorized Codex repository turn receives an evidence manifest pinned to its effective branch input, task, attempt, policy grant, selected skills and graph revision. Only approved decisions for that task and scope and up to five inferred summaries of source already selected for the thread are eligible. Extracted proposals stay out. Each new turn sends changes and removals relative to the last accepted context. Interrupted turns may repeat the bounded active set. The on-disk receipt keeps IDs, hashes, timestamps and token totals reported by the provider, without storing prompts. Pending means prepared. Accepted requires a native turn ID. Returned requires a structured reply for that same turn. Neither the delivery event nor the response event proves model comprehension.

The operator decision transaction invalidates the latest affected worker receipts. The worker checks intent when submitting, on response, after checks, before saving a proposal and on review. The integration service checks again before publication is claimed. A change during a turn discards stale results within the original turn budget. Conflicts stop affected workers. Reconnection verifies the original grant and account and reuses a completed response's existing receipt. A checkpoint with an incompatible prompt, policy, account, branch or grant requires a retry.

### Repair after reviewed output

Codex approve, verify and candidate commands optionally accept repair_on_failure. The board shows this consent beside the applicable control. It covers at most one additional attempt following a recorded failed check or a blocked local candidate. The explicit repair action binds to the task version, attempt and current branch. The scheduler rechecks the active run, capacity, dependencies, provider, branch and policy, reopens the same task and creates a single queue ticket transactionally. The event references the prior attempt, candidate or verification and approved target. Original reviewed branches and evidence remain immutable. Dependent tasks only advance on publication of the successful repair.

The next attempt receives a short reason and bounded redacted log lines from the failed branch or candidate. No earlier file contents are copied to the new worker. It must use current authorized inputs. Missing evidence, exhausted attempts and external target moves fail closed. The checkbox never authorizes a new commit or merge.

### Verification and restart recovery

Migration 014 binds command and preview evidence to committed snapshots. An immutable proposal run can contain a recovery hash. Its matching entry in the existing private worker checkpoint includes the receipt ID, candidate digest and bounded test result metadata or a redacted failure diagnostic. Both records commit in the same database transaction. A replay of the confirmed native response must match the receipt, candidate, attempt, snapshot, turn and result hash. A mismatch stops execution. A saved failure follows the existing repair budget. Recovery restores recorded results only. A crash before the result transaction commits can require repeating an isolated check. Restoring the result grants no permission to write or publish a branch.

Preview captures use an isolated runner with a temporary loopback origin. It has no access to the desktop operator API. A frontend that requires a separate backend can render an error state. The page and request error counts accompany the screenshot and do not establish application correctness.

### Snapshot queries on the product branch

POST /api/v1/projects/{project_id}/knowledge/graph/query accepts one SELECT and a live committed snapshot identity. Only sanitized symbols, links, features and effective facts are materialized in a disposable SQLite database. It has no connection to the application database. The connection uses query-only mode, an allowlist of read operations and scalar or aggregate functions, no attached databases, no extensions, a 50,000-instruction budget and a 150 ms execution deadline. Results are capped at 100 rows and 64 KiB. The service checks the branch head and fact revision again before returning. A denied request never returns SQL diagnostics or paths.

### Evidence questions on the product branch

A read-only repository chat can request source, semantic, intentional or operational evidence explicitly. Automatic mode recognizes questions about decisions and checks and otherwise uses the source workflow. Approved decisions and recorded observations are ranked locally, preserving both sides of disputes. Static explanations may target saved architecture on the selected branch. Local findings identify their evidence and status. A structured question with no match returns insufficient evidence. Source answers may use compact inferred hints for navigation, but must cite the committed excerpts. Read-only replies cannot propose board actions and a historical scope cannot authorize regular chat.
