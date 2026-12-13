# Third-party dependencies

The bootstrap uses FastAPI, Pydantic, Uvicorn, Next.js and React. The pinned package files retain their upstream license notices. The lockfiles identify the transitive packages and exact distributions.

| Dependency | License |
|---|---|
| [FastAPI](https://pypi.org/project/fastapi/0.165.0/) | MIT |
| [Pydantic](https://pypi.org/project/pydantic/2.13.4/) | MIT |
| [Uvicorn](https://pypi.org/project/uvicorn/0.49.0/) | BSD-3-Clause |
| [Next.js](https://github.com/vercel/next.js/blob/v16.4.6/license.md) | MIT |
| [React](https://github.com/facebook/react/blob/v19.2.7/LICENSE) | MIT |
| [Playwright](https://github.com/microsoft/playwright/blob/v1.65.1/LICENSE) | Apache-2.0 |
| [openapi-typescript](https://github.com/openapi-ts/openapi-typescript/blob/main/LICENSE) | MIT |
| [TypeScript](https://github.com/microsoft/TypeScript/blob/v5.9.3/LICENSE.txt) | Apache-2.0 |
| [Tree-sitter Python bindings](https://pypi.org/project/tree-sitter/0.27.0/) | MIT |
| [Tree-sitter JavaScript grammar](https://pypi.org/project/tree-sitter-javascript/0.25.0/) | MIT |
| [Tree-sitter TypeScript and TSX grammars](https://pypi.org/project/tree-sitter-typescript/0.23.2/) | MIT |
| [Google Gen AI SDK](https://pypi.org/project/google-genai/3.6.1/) (optional) | Apache-2.0 |
| [MCP Python SDK](https://pypi.org/project/mcp/2.3.0/) (optional) | MIT |
| [RTK v1.2.0](https://github.com/rtk-ai/rtk/blob/v1.2.0/DISCLAIMER.md) (external, optional) | Apache-2.0 CLI source. Upstream prebuilt binaries also contain the BUSL-1.1 engine. |
| [Codex CLI 0.177.1](https://www.npmjs.com/package/@openai/codex/v/0.177.1) (optional local installation) | Apache-2.0 |
| [OpenCode CLI 1.19.6](https://www.npmjs.com/package/opencode-ai/v/1.19.6) (optional local installation) | MIT |

## Windows runtime distribution

- CPython 3.12.16 for Windows x64 includes the Python Software Foundation license and upstream notices in `runtime/python/LICENSE.txt`. The bundled runtime is drawn from the installed standalone CPython distribution.
- The pinned Node.js 26.12.1 x64 distribution and its compiled libraries retain their notices in `notices/Node-LICENSE.txt`.
- Installed Python packages retain their license metadata with the runtime. The `notices/npm` directory contains upstream notices collected from the locked web build. The portable runtime includes the production Next.js trace.
- Git, Docker, browsers for repository checks and Codex are external to the ZIP. User accounts and project data are excluded.
