# GraphSync local Windows release

The Windows x64 build is for one trusted user on a local machine. Follow the [Windows guide](WINDOWS.md) to start the board, register a repository and run a task. The [Codex guide](CODEX.md) describes the supported inputs and run limits. This record describes the original ZIP. The merged source includes later changes.

## Build identity

| Item | Value |
| --- | --- |
| Product branch | `codex/product` at packaging time |
| Packaged revision | `9004e5a4a0e0c4dae19b754af61d7c72a6bba6b6` |
| Local artifact | `.graphsync/release/GraphSync-Windows-x64-9004e5a4.zip` |
| SHA-256 | `cf4f41fa2c328b27c296f676d5dbd135ede6033339e8a8f290d2576cbb740ba1` |
| ZIP contents | 61,028,397 bytes and 3,000 unique entries |
| Included runtimes | Python 3.12.16 and Node.js 26.12.1 |
| Packaged Next.js build | `hli30kuBI9jLFTNL-_Md2` |

The ZIP includes a revision manifest and [third-party notices](../THIRD_PARTY_NOTICES.md). Its companion checksum identifies this build. Keep the original archive and back up the installation's local data before switching versions.

## What was exercised

The package smoke test used an isolated profile on the build machine. Signed-in Codex tests used separate test repositories and services on the product branch. The following logs are local artifacts under `.graphsync/`. The [handoff notes](TODO.md) associate those runs with their source changes.

| Check | Observed result | Local evidence |
| --- | --- | --- |
| Windows package | Extracted into a path with spaces. Both services started with system Python, Node and npm absent from PATH. Playwright registered a Git checkout. The project survived shutdown and restart. Anonymous API access was denied and SQLite checks passed. | `portable-web.log`, `portable-zip.log`, `portable-launch.log` |
| Signed-in workflow | Chat created work, delivered a reviewed project skill to chat and implementation, and showed routing details. Codex edited a test repository, ran its build and tests and produced a reviewable change. The operator approved the local merge. | `board-real-final.log`, `workforce-live.log` |
| Parallel execution and recovery | Two independent sessions resumed after a forced process exit with their original thread and attempt IDs. Dependent work waited for integration. The recovery checks covered reuse of completed verification. | `restart-fixed.log`, `managed-signed.log`, `managed-ui2.log` |
| Failure repair | An intentional check failure triggered a correction. A separate Git conflict produced a bounded repair on the original task. The final approved result retained both changes. The budget check rejected excess work. | `verification-live.log`, `repair-ui.log`, `repair-limit.log` |
| Permissions and previews | Exercised revocation, branch scope, redaction, desktop and phone layouts, both themes and isolated preview capture. Preview containers cannot reach the host API. | `operators4-live.log`, `verification-web2.log`, `pv-live.log` |
| Project regression checks | GraphSync's own isolated build and test commands passed. The earlier host backend suite passed 232 tests and skipped 20. Later repair and packaging edits received focused checks. | `restart-self.log`, `host-reg13.log`, `repair-output1.log`, package logs above |

## Operating limits

- Keep both services on loopback. The ZIP is unsigned. Testing on a fresh Windows installation and independent security and accessibility reviews remain outstanding.
- Git for Windows, Docker with a Linux engine and a signed-in native Codex client are external prerequisites for repository execution. The account supplies the coding session and, where available, a separate low-effort System 1 model. The board identifies local fallback routing. **Loaded skills** records delivery of reviewed, committed instructions. It cannot guarantee the model followed them.
- Automated verification supports the documented Node/npm and Python projects using eligible committed inputs and public dependencies. Private registries, tests requiring external services and other build systems need separate support. An unavailable prerequisite or exhausted repair budget requires intervention.
- The operator approves commits and local integration separately. A repaired change needs fresh review. No remote push or deployment is part of this release. OpenCode is deferred.
