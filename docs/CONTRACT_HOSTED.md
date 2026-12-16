# Contract: hosted large model, settings and chatbot (lead-owned)

Base: `92ba1e1` on `codex/full-factory-build`. This file is the shared coordination surface for sub-agents.

## Decisions
- Provider: **OpenAI-compatible Chat Completions** (`POST {base_url}/chat/completions`). Covers OpenAI, Azure-compatible gateways, OpenRouter, Ollama cloud and compatible servers.
- User key: entered in the website Settings UI, stored **server-side only**, never returned to the browser, never logged, never committed. UI shows only `configured`, `key_hint` (last 4 chars) and health.
- Small models remain local Ollama: `d1-omni:latest` for routing/decisions, `hf.co/Xylolabs/clairic-flash-GGUF:Q4_K_M` for KG extraction/synthesis. They are unchanged by this contract.
- Large model is optional. Core GraphSync must work with no key.
- The large-model chatbot may call only these **GraphSync MCP tool names**, executed in-process under the caller's exact snapshot:
  - `lookup_symbol(query, limit?)`
  - `symbol_references(node_id, direction?, limit?)`
  - `trace_relationships(node_id, direction?, depth?, limit?)`
  - `read_source(evidence_id)`
  - `ask_knowledge(question)`
- No arbitrary HTTP, shell, SQL writes, file writes, or MCP config expansion from the chatbot.

## Wire contract (lead freezes these names)
Settings:
```text
GET    /api/v1/settings/models -> ModelSettingsView
POST   /api/v1/settings/models  <- ModelSettingsInput -> ModelSettingsView
DELETE /api/v1/settings/models  -> ModelSettingsView
POST   /api/v1/settings/models/test -> ProviderProbe

ModelSettingsInput = {
  provider: "openai-compatible",
  base_url: str,            # http(s) origin only, no path
  model: str,               # provider model id
  api_key: str              # write-only
}
ModelSettingsView = {
  configured: bool,
  provider: "openai-compatible" | null,
  base_url: str | null,
  model: str | null,
  key_hint: str | null,     # last four chars only
  updated_at: str | null
}
ProviderProbe = { ok: bool, detail: str, latency_ms: int }
```
Chat:
```text
POST /api/v1/chat <- ChatRequest -> ChatReply

ChatMessage = { role: "user" | "assistant", content: str }
ChatRequest = {
  snapshot_id: UUID, ref: str, commit_sha: str,
  messages: tuple[ChatMessage, ...] (1..20),
  max_rounds: int (1..4, default 3)
}
ChatToolCall = {
  id: str, name: str, arguments: dict, status: "ok"|"empty"|"denied"|"failed",
  summary: str
}
ChatReply = {
  answer: str,
  tool_calls: tuple[ChatToolCall, ...],
  scope: Snapshot,
  stopped_reason: "answer"|"tool_limit"|"unavailable"|"scope_denied",
  usage: { input_tokens: int|null, output_tokens: int|null, model: str }
}
```

## Ownership
- **Lead owns**: `backend/app/main.py`, `backend/app/contracts/`, `backend/app/db/database.py`, `backend/app/db/repositories.py`, `frontend/lib/api.generated.ts`, `frontend/lib/client.ts`, `frontend/app/workspace.tsx`, `docs/TODO.md`, lockfiles and merges.
- **Agent H (hosted backend)** owns new files only: `backend/app/integrations/openai_compatible.py`, `backend/app/providers/`, `backend/app/db/operator_settings.py`, `backend/app/db/migrations/011_operator_settings.sql`, `backend/app/api/settings_api.py`, `backend/app/chat/`, `backend/tests/test_hosted_chat.py`. It must not edit shared files; it returns exact wiring steps.
- **Agent U (chat/settings UI)** owns new files only: `frontend/app/settings.tsx`, `frontend/app/chat.tsx`, `frontend/app/chat.css`, `frontend/tests/chat.spec.ts`. It must not edit shared files; it returns exact wiring steps.
- **Agent K (knowledge backend)** owns new files only: `backend/app/knowledge/facts.py`, `backend/app/knowledge/incremental.py`, `backend/app/db/migrations/012_facts.sql`, `backend/app/api/facts_api.py`, `backend/tests/test_facts.py`. It must not edit shared files; it returns exact wiring steps.

## Verification expected from every agent
- Backend: `python -B -m unittest discover -s tests -p <their_test>.py -v` from `backend` using `.venv`.
- Frontend: `npx tsc --noEmit` and a Playwright spec if UI is owned.
- Return: changed paths, exact wiring steps into shared files, test output, known gaps, and whether any contract was changed (none allowed without lead approval).
