# Dependency probes

From `backend`, run `uv run --locked python -B -m app.integrations`. This parses local fixtures with Python AST and the JS, TS and TSX grammars. RTK is optional and the probe runs only the fixed version command on the pinned Windows executable. The command reports Gemini configuration without contacting the provider.

Install the optional Gemini SDK with `uv sync --locked --extra gemini`. To opt into a live smoke test, set `GEMINI_API_KEY` and `GRAPHSYNC_GEMINI_MODEL` privately in the backend environment, then run `uv run --locked --extra gemini python -B -m app.integrations --live`. The model must be an exact Gemini Developer API v1 model ID available to the configured key. The smoke test sends one fixed synthetic prompt with a 128 output-token cap. SDK retries, redirects, continuation and tool calls are disabled. A quota or rate-limit rejection closes that adapter's request budget.

The JSON report records attempted requests and provider-reported counts where available. Shared usage reports generated-candidate tokens as output. Gemini-only metadata reports thought tokens and the provider's total separately. Missing counts remain null.
