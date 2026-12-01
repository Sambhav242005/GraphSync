# Real pull request verification

This benchmark uses the real merged [p-limit PR 108](https://github.com/sindresorhus/p-limit/pull/108), not invented CI artifacts. Its immutable fixture metadata is in `scripts/benchmarks/pr108.json`. The base is `42599ebbbb1228a5bdab381fcf8f4ac20eb8d551`; the head is `1183b5d50a21a3b5825bdf111341552d3de35701`.

```powershell
$env:PYTHONPATH = 'backend'
backend\.venv\Scripts\python.exe scripts/benchmark_real_pr.py .graphsync/evidence/real-pr-108 --prepare --preflight
backend\.venv\Scripts\python.exe scripts/benchmark_real_pr.py .graphsync/evidence/real-pr-108 --output .graphsync/evidence/real-pr-108/final-v3
backend\.venv\Scripts\python.exe scripts/render_triage_benchmark.py .graphsync/evidence/real-pr-108/final-v3
```

Preparation creates only owned detached checkouts under `.graphsync/evidence`, fetches the PR and base, and installs repository dependencies with install scripts disabled. It does not modify a human checkout or publish changes. Initial local setup honored an npm configuration that disabled lockfile generation; `environment.json` and the dependency inventories record identical installed dependency fingerprints for base and head. The committed preparer explicitly requests lockfiles on fresh installations. Do not infer historical dependency reproducibility from the pinned Git revision alone.

The independent Node regression test is committed separately from upstream source. It checks detached mapping sharing capacity with direct jobs, ordering/index arguments, and ignoring an unrelated call-time receiver. Preflight requires it to fail on base and pass on head, and requires head's upstream AVA suite and type checks to pass. Full npm checks are also run on both revisions. Expected outcomes are saved before the model comparison and withheld from model prompts.

Each Codex arm independently requests real `git diff`, `git log`, committed source reads and fixed test commands through a validated dispatcher. The model cannot supply arbitrary shell commands, paths or revisions. Tracked source modifications and revision drift invalidate test/source requests. Command argv, working directory, exit status, output, stderr and duration are retained for every invocation. Tests run again per arm; these are not timed replays of preflight logs.

All LLM receives raw results. Compact preserves source and diff verbatim and filters long test logs deterministically. System One also preserves code and uses advisory D1 routing and Clairic extraction for long test results; exact source-line validation and deterministic fallback apply. Their traces stay outside the primary model's context. Missing model runtimes do not authorize additional tools.

Sol 6.1 uses the existing Codex login and the same low reasoning effort and batched decision protocol as `CODEX_BENCHMARK.md`. CLI startup, repeated harness context and local command execution are included in elapsed time. Subscription usage is not an API invoice. The first pilot compacted source too aggressively and was superseded. The `final-v2` attempt stalled during Codex CLI shutdown; `final-v3` records the final run, including a failed compact attempt and its explicitly labeled retry. Completed-turn collection and Windows cleanup errors are covered by offline regression tests.

On this machine, Node 26.13.1 reproduced two independent base failures and two head passes. Head's 22 upstream runtime tests and type checks passed. Full npm test failed on both base and head with the same TypeScript project-service errors. This verifies the specific fix while retaining an unresolved full-check limitation. It does not certify GitHub CI's Node 20/22/24 matrix, release readiness, production sandbox isolation, or general agent accuracy. No merge, review comment, push, or release is performed.

The compact retry is an additional attempt, not a replacement of its failed report. Failed-attempt provider usage is only partially known, so do not claim aggregate cost or token savings by excluding it. Successful-attempt rows may be compared descriptively, with that limitation visible.

## System One first, single-run variant

Run `scripts/benchmark_system_one_first.py .graphsync/evidence/real-pr-108 .graphsync/evidence/real-pr-108/system-one-first-v1` with the backend environment. D1 chooses the order of a fixed ten-action Git/test catalog. GraphSync executes those actions, validates paths/revisions, and ensures required coverage; Clairic extracts long test results. Only after collection does Sol receive one final-review request, with no tools and no retries. This is bounded evidence gathering, not an unrestricted small-model shell. No other benchmark arms are run. The observed run passed all review/citation checks in 31.651 seconds with 28,549 Codex tokens; the historical baseline was not rerun.

## System One with structural KG

Add `--kg` to the single-variant command and use a fresh output directory. GraphSync's existing `StructuralIndexer` and `project_index` build separate structural graphs for the pinned base/head, saved under `kg/`. These are benchmark-local graph exports using the production parser/projection, not a query of the website database or its semantic/history facts.

Git diff identifies changed lines; AST graph nodes identify containing definitions/tests and bounded related candidates. D1 receives only candidate metadata and selects optional additional context, including an explicit abstention. Exact snippets are read from the matching Git commit and verified against indexed content hashes. Changed-line windows remain a deterministic minimum. Unsupported/failed indexed files fall back to scoped source reads. Truncated node excerpts are labeled. The source actions that sent whole files are replaced by this retrieval path.

The single `system-one-kg-v1` run passed all checks in 37.221 seconds with one Sol call and 24,166 Sol tokens, versus the previously measured 28,549-token System One run. No baseline was rerun. Graphs contained 113 nodes/369 edges on base and 121 nodes/387 edges on head. D1 abstained from optional neighbor selection on both revisions, so this case demonstrates graph indexing/querying, hash-validated changed-line retrieval and a smaller packet; it does not demonstrate a benefit from additional graph relationships or isolate a KG-only savings effect.
