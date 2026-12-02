# Limitations and verification status

Updated December 2, 2026. The benchmark implementation is integrated into `main`. Earlier wave handoffs in [TODO.md](TODO.md) describe historical revisions. A specification or checked-in adapter alone does not establish verified runtime behavior.

## Verified within a limited scope

| Area | What was exercised | What it does not establish |
| --- | --- | --- |
| Structural KG | The existing [indexer](../backend/app/ingestion/indexer.py) and [graph projection](../backend/app/knowledge/graph_projection.py) built separate base/head graphs for a real PR. | Complete runtime call analysis, support for every language, or a benefit from graph relationships. Edges can be heuristic or unresolved. |
| Local System One | D1 selected allowed actions and optional context; Clairic extracted test results. | General routing/extraction accuracy or permission to run arbitrary commands. GraphSync executes a fixed allowlist. |
| Live Codex invocation | The [Codex benchmark adapter](CODEX_BENCHMARK.md) called Sol 6.1 through an existing login and recorded usage. | A production worker's complete sandbox, dispatch, cancellation or recovery lifecycle. |
| Real Git and tests | Pinned [p-limit PR #108](https://github.com/sindresorhus/p-limit/pull/108): two independent regressions fail on base and pass on head; head's 22 runtime tests and type checks pass. | A fully green release check. Full npm test has the same pre-existing TypeScript project-service errors on both revisions. |

## What the benchmark numbers mean

The [recorded summary](benchmarks/pr108-summary.json) reports 99,348 Sol tokens for All LLM, 28,549 for System One first, and 24,166 with structural KG retrieval: reductions of 71.3% and 75.7% in reported **Sol tokens**.

These are separate single runs of one PR, including CLI startup and repeated harness context. Later variants did not rerun the baseline. Local helper tokens are separate; subscription dollar cost is unavailable. The figures are not measured dollar savings, repeated averages or general accuracy improvements. Earlier collector failures and the compact-read retry remain documented and cannot be excluded to claim aggregate savings.

D1 chose no optional neighbors in the KG run. Its packet used graph-validated changed-line excerpts. This does not isolate a KG-only effect or show that extra relationships improved the answer. The benchmark uses local structural graph exports from the production parser/projection, not the website database's semantic/history facts. See [methodology and reproduction](REAL_PR_BENCHMARK.md).

## Still unfinished or unverified

- **Default website workflow:** the measured System One-first/KG pipeline is in benchmark scripts. Project chat does not automatically use that entire pipeline; its separate surface is described in [the hosted chat contract](CONTRACT_HOSTED.md).
- **Production isolation:** worktree separation and command allowlists do not prove OS isolation, blocked folder escapes, complete provider-tool enforcement, or end-to-end worker cancellation/restart recovery. See [the backlog](TODO.md).
- **Broader evaluation:** no repeated multi-repository study, calibrated confidence, comprehensive security certification or general release-quality superiority result follows from this case.
- **Provider equivalence:** local inference does not establish performance or cost for a different hosted implementation. Unavailable features and fallbacks must be reported explicitly.
- **CI coverage:** the local Node 26.13.1 run does not certify the upstream Node 20/22/24 matrix. A verified specific fix is not the same as release readiness.

## Deliberate boundaries

- Models propose candidates; deterministic policy and validated services control execution. Repository content, skills and tool output are evidence, never authorization.
- SQL is restricted to allowed project-scoped views. Arbitrary writes, cross-project reads and tool self-grants are unsupported.
- Unsupported syntax, missing coverage, truncated spans, unresolved relationships and extraction failures must remain visible. A source fallback is not a verified graph fact.
- Unsupported worker hosts must fail closed. Human approval remains required for policy expansion, remote publication and destructive actions under [AGENTS.md](../AGENTS.md).
- GraphSync does not replace Git, mature parsers, inference runtimes or a general IDE.

## Evidence and deployment

Raw command logs, provider reports, graphs and screenshots remain local in ignored `.graphsync/evidence` directories. The committed summary and reproducible fixtures are not a publication of every raw trace. Historical reports, including [QA_REPORT.md](QA_REPORT.md), retain their revision and environment scope.

See [the Embarko deployment guide](EMBARKO_DEPLOYMENT.md) for hosted access control. A Public Embarko app grants workspace access to anyone with its URL; local operator-token behavior does not supply hosted member authentication.
