# Code exploration and optional integrations

## Explore a revision

Open **Knowledge graph**, select a branch snapshot, and click **Index revision**. GraphSync parses Python, JavaScript, TypeScript, and React JSX/TSX. The **Repository map** shows connected nodes grouped by directory. Select a node for evidence, or use **Impact analysis** to follow incoming or outgoing relationships up to three steps. The explorer labels coverage limits and heuristic or unresolved references.

Open **Feature map** from the sidebar or the Knowledge graph. Choose a branch and select **Generate feature map** to run the local Ollama extraction model (Clairic Flash by default). Select an inferred feature to see the implementing symbol, its source lines, and the model that proposed it. Refresh to continue a partial extraction. The Knowledge map and Feature map share the saved results for that revision.

From **Source evidence**, show the exact excerpt and draft a bounded replacement. **Preview edit** displays the diff and checks the candidate file's grammar. **Start shadow graph** analyzes unsaved changes in an isolated session. After reviewing a valid preview, approve it and click **Commit to new branch** to create a local `factory/edits/` branch. Refresh branches to index the new revision.

**Search by concept** uses local symbol and path ranking with common code vocabulary. For optional Google AI Studio reranking, install the `gemini` extra, set `GRAPHSYNC_ENABLE_GEMINI_EMBEDDINGS=1` and `GRAPHSYNC_GEMINI_EMBEDDING_API_KEY` in the backend environment, then explicitly select Google AI Studio in the search form. The hosted request uses small redacted query and symbol metadata inputs. [Gemini Developer API embeddings](https://ai.google.dev/gemini-api/docs/embeddings)

Open **Project skills** to review committed `SKILL.md` files under `.agents/skills`, `.claude/skills`, `.codex/skills`, `.opencode/skills`, or `skills`. Each enabled selection is pinned to the reviewed content hash on that branch. A changed file needs a new review. Enabled skills are eligible for advisory ranking under the existing tool policy.

## Providers and tools

Run `uv run --locked python -B -m app.integrations` from `backend` to check the local parser and RTK dependencies. The [integration guide](../backend/app/integrations/README.md) describes the optional Gemini smoke test.

The optional local MCP adapter runs over stdio. From `backend`, run `uv sync --locked --extra mcp` and start `uv run --locked --extra mcp python -B -m app.integrations.graph_mcp`. Set `GRAPHSYNC_MCP_PROJECT`, `GRAPHSYNC_MCP_SNAPSHOT`, `GRAPHSYNC_MCP_REF`, `GRAPHSYNC_MCP_COMMIT`, and the local `GRAPHSYNC_API_TOKEN` for the exact indexed snapshot before launching. The adapter connects to the loopback API on `GRAPHSYNC_API_PORT`, default `8000`, and exposes `ask_knowledge` as a revision-bound knowledge tool.

The local-only Ollama provider uses `d1-omni:latest` for decisions and `hf.co/Xylolabs/clairic-flash-GGUF:Q4_K_M` for extraction and synthesis. Install Clairic Flash with `ollama pull hf.co/Xylolabs/clairic-flash-GGUF:Q4_K_M`. Override the installed tags with `GRAPHSYNC_OLLAMA_DECISION_MODEL` and `GRAPHSYNC_OLLAMA_EXTRACTION_MODEL`. Set `GRAPHSYNC_SKILL_ROOTS` to the absolute local folders that may be registered as skill sources; separate multiple roots with the platform path separator. Hosted providers remain opt-in and are not required for the local release. Browser captures for the history, map, answer, model and skill-source flows are in `.graphsync/evidence/studio`.

Open **Settings** in a project to configure an optional OpenAI-compatible large model for **Project chat**. The key is sent once over the local authenticated proxy, stored in a permission-restricted file beside the SQLite database, and never returned to the browser, logged or committed. The UI only shows a four-character hint and health. The chat model may call the allowlisted GraphSync read tools (`lookup_symbol`, `symbol_references`, `trace_relationships`, `read_source`, `ask_knowledge`) in process under the selected snapshot; it cannot run shell commands, arbitrary HTTP, SQL writes or other MCP servers. Loopback base URLs work by default; remote HTTPS origins require `GRAPHSYNC_HOSTED_ALLOW_NONLOOPBACK=1`. These settings are separate from the Codex account used on the board. Browser captures for settings and chat are in `.graphsync/evidence/chat`.

The workspace now includes **Living architecture** (System/Feature/Code evidence, revision history and clearly labeled branch comparison), **Read-only SQL** (allowlisted project-scoped views with mutation denied), and **Capabilities** (catalog vs granted vs exposed vs used, denial reasons, and clarification inbox). The execution runtime exposes dispatch, checks, repair and merge-gating APIs for workers; no provider process starts until a dispatch is made with an allowlisted adapter. Browser captures are in `.graphsync/evidence/living` and `.graphsync/evidence/capabilities`.

## Cloudflare skill ranking

To enable hosted skill ranking, set `GRAPHSYNC_ENABLE_CLOUDFLARE_DECISIONS=1`, `GRAPHSYNC_CLOUDFLARE_ACCOUNT_ID`, and `GRAPHSYNC_CLOUDFLARE_API_TOKEN` in the backend environment. Select **Ask Cloudflare Workers AI** when ranking. The default model is Clef Flash. Set `GRAPHSYNC_CLOUDFLARE_DECISION_MODEL=jev` to use pinned Jev 1.14 through Cloudflare. The project page reports the model or local fallback used for the decision. [Clef Flash](https://developers.cloudflare.com/workers-ai/models/clef-flash/) · [Jev 1.14](https://developers.cloudflare.com/ai/models/typesafe/jev-1.14.0/)
