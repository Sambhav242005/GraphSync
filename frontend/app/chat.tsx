"use client";

import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { request, WorkspaceError } from "@/lib/client";
import type { Snapshot } from "@/lib/workspace";
import { modelSettingsChangedEvent, type ModelSettingsView } from "./settings";
import "./chat.css";

const settingsPath = "/api/workspace/settings/models";
const chatPath = "/api/workspace/chat";

type ChatRole = "user" | "assistant";
type ChatMessage = { role: ChatRole; content: string };
type ToolStatus = "ok" | "empty" | "denied" | "failed";
type ChatToolCall = {
  id: string;
  name: string;
  arguments: Record<string, unknown>;
  status: ToolStatus;
  summary: string;
};
type ChatReply = {
  answer: string;
  tool_calls: ChatToolCall[];
  scope: Snapshot;
  stopped_reason: "answer" | "tool_limit" | "unavailable" | "scope_denied";
  usage: { input_tokens: number | null; output_tokens: number | null; model: string };
};
type KnowledgeMapView = { items?: unknown[]; state?: string };
type DisplayMessage = {
  id: number;
  role: ChatRole;
  content: string;
  toolCalls?: ChatToolCall[];
  stoppedReason?: ChatReply["stopped_reason"];
  usage?: ChatReply["usage"];
};
const stoppedLabels: Record<ChatReply["stopped_reason"], string> = {
  answer: "Answer complete",
  tool_limit: "Stopped at tool limit",
  unavailable: "Model unavailable",
  scope_denied: "Scope denied",
};

function describeError(error: unknown): string {
  const status = error instanceof WorkspaceError ? error.status : 0;
  const detail = error instanceof Error && error.message ? error.message : "Unexpected error.";
  if (status === 401) return "Chat failed (401): the hosted model key was rejected. Update it in Settings.";
  if (status === 403) return "Chat failed (403): the model action or tool was denied by policy.";
  if (status === 503) return "Chat failed (503): the hosted model is unavailable. Check Settings or try again later.";
  return `Chat failed: ${detail}`;
}

function shortRef(ref: string): string {
  return ref.split("/").filter(Boolean).at(-1) ?? ref;
}

export function Chat({ snapshot }: { snapshot: Snapshot }) {
  const [messages, setMessages] = useState<DisplayMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [settings, setSettings] = useState<{ view?: ModelSettingsView; error?: string }>({});
  const [map, setMap] = useState<{ items?: number; error?: string }>({});
  const active = useRef<AbortController | null>(null);
  const sequence = useRef(0);
  const end = useRef<HTMLLIElement | null>(null);
  const listId = useId();
  const snapshotKey = `${snapshot.id}|${snapshot.ref}|${snapshot.commit_sha}`;

  useEffect(() => () => active.current?.abort(), []);

  useEffect(() => {
    function refresh() {
      request<ModelSettingsView>(settingsPath)
        .then((view) => setSettings({ view }))
        .catch((reason: Error) => setSettings({ error: reason.message }));
    }
    window.addEventListener(modelSettingsChangedEvent, refresh);
    return () => window.removeEventListener(modelSettingsChangedEvent, refresh);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    request<ModelSettingsView>(settingsPath, controller.signal)
      .then((view) => {
        if (!controller.signal.aborted) setSettings({ view });
      })
      .catch((reason: Error) => {
        if (!controller.signal.aborted) setSettings({ error: reason.message });
      });
    const query = new URLSearchParams({ ref: snapshot.ref, commit: snapshot.commit_sha });
    request<KnowledgeMapView>(`/api/workspace/projects/${snapshot.project_id}/knowledge/map?${query}`, controller.signal)
      .then((view) => {
        if (!controller.signal.aborted) setMap({ items: Array.isArray(view?.items) ? view.items.length : 0 });
      })
      .catch((reason: Error) => {
        if (!controller.signal.aborted) setMap({ error: reason.message });
      });
    return () => controller.abort();
  }, [snapshotKey, snapshot.project_id, snapshot.id, snapshot.ref, snapshot.commit_sha]);

  useEffect(() => {
    end.current?.scrollIntoView({ block: "nearest" });
  }, [messages]);

  async function submit(text: string) {
    const content = text.trim();
    if (!content || pending) return;
    const history: ChatMessage[] = messages.map(({ role, content: value }) => ({ role, content: value }));
    const outgoing: ChatMessage[] = [...history.slice(-19), { role: "user", content }];
    const controller = new AbortController();
    active.current = controller;
    sequence.current += 1;
    const userId = sequence.current;
    setMessages((previous) => [...previous, { id: userId, role: "user", content }]);
    setDraft("");
    setError("");
    setPending(true);
    try {
      const reply = await request<ChatReply>(chatPath, controller.signal, {
        snapshot_id: snapshot.id, ref: snapshot.ref, commit_sha: snapshot.commit_sha,
        messages: outgoing, max_rounds: 3,
      });
      if (controller.signal.aborted) return;
      if (reply?.scope?.id !== snapshot.id || reply.scope.project_id !== snapshot.project_id ||
          reply.scope.commit_sha !== snapshot.commit_sha) {
        throw new WorkspaceError(409, "The answer did not match the selected branch revision.");
      }
      sequence.current += 1;
      setMessages((previous) => [...previous, {
        id: sequence.current, role: "assistant", content: reply.answer ?? "",
        toolCalls: Array.isArray(reply.tool_calls) ? reply.tool_calls : [],
        stoppedReason: reply.stopped_reason, usage: reply.usage,
      }]);
    } catch (reason) {
      if (!controller.signal.aborted) setError(describeError(reason));
    } finally {
      if (!controller.signal.aborted) setPending(false);
      active.current = null;
    }
  }

  function onSend(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void submit(draft);
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      event.currentTarget.form?.requestSubmit();
    }
  }

  const lastAssistant = [...messages].reverse().find((item) => item.role === "assistant");
  const failedTools = lastAssistant?.toolCalls?.filter((tool) => tool.status === "denied" || tool.status === "failed") ?? [];

  return <section className="chat-view" aria-label="Project chat">
    <header className="chat-head">
      <div>
        <h2>Ask this branch</h2>
        <p className="chat-note">Answers are scoped to the selected revision. Tool calls run in process with your snapshot.</p>
      </div>
      <span className="chat-scope"><code>{shortRef(snapshot.ref)} @ {snapshot.commit_sha.slice(0, 7)}</code></span>
    </header>

    <div className="chat-context" role="status">
      <span data-state={settings.view?.configured ? "configured" : "unconfigured"}>
        {settings.view ? settings.view.configured
          ? `Hosted model ${settings.view.model ?? "unknown"}` : "No hosted model configured"
          : settings.error ? "Model status unavailable" : "Checking model status…"}
      </span>
      <span>{map.items === undefined ? map.error ? "Knowledge map unavailable" : "Reading knowledge map…" : `${map.items} indexed items`}</span>
    </div>
    {settings.view && !settings.view.configured && <p className="chat-notice" role="status">
      Add a hosted model in Settings to enable large-model answers. Local models continue to route tasks and extract evidence.
    </p>}

    <ol className="chat-messages" aria-label="Conversation" id={listId}>
      {messages.length === 0 && <li className="chat-empty" role="status">
        <h3>No messages yet</h3>
        <p>Ask about a component, a code path or a change on this branch.</p>
      </li>}
      {messages.map((item) => <li key={item.id} className="chat-message" data-role={item.role}>
        <div className="chat-message-head"><strong>{item.role === "user" ? "You" : "Assistant"}</strong>
          {item.role === "assistant" && item.stoppedReason &&
            <span className="chat-stopped" data-stopped={item.stoppedReason}>{stoppedLabels[item.stoppedReason] ?? item.stoppedReason}</span>}
        </div>
        <p className="chat-content">{item.content}</p>
        {item.toolCalls && item.toolCalls.length > 0 && <ul className="chat-tools" aria-label="Tool calls">
          {item.toolCalls.map((tool) => <li key={tool.id} className="chat-tool" data-status={tool.status}>
            <code>{tool.name}</code><span className="chat-tool-status">{tool.status}</span><span>{tool.summary}</span>
          </li>)}
        </ul>}
        {item.usage && <p className="chat-usage">
          {item.usage.model} · {item.usage.input_tokens ?? "?"} in / {item.usage.output_tokens ?? "?"} out
        </p>}
      </li>)}
      <li ref={end} className="chat-end" aria-hidden="true" />
    </ol>

    {failedTools.length > 0 && <div className="chat-alert" role="alert">
      <strong>Tool call blocked</strong>
      <ul>{failedTools.map((tool) => <li key={tool.id}><code>{tool.name}</code> · {tool.status} · {tool.summary}</li>)}</ul>
    </div>}
    {error && <p className="chat-alert" role="alert">{error}</p>}

    <form className="chat-compose" onSubmit={onSend}>
      <label htmlFor={`${listId}-input`}>Message</label>
      <textarea id={`${listId}-input`} rows={3} maxLength={4000} required value={draft}
        placeholder="What depends on the authentication component?" onChange={(event) => setDraft(event.target.value)}
        onKeyDown={onKeyDown} />
      <div className="chat-actions">
        <button type="submit" className="chat-button chat-primary" disabled={pending || !draft.trim()}>
          {pending ? "Sending…" : "Send message"}
        </button>
        <button type="button" className="chat-button" disabled={!pending} onClick={() => active.current?.abort()}>Stop</button>
        <span className="chat-note">Ctrl/⌘ + Enter to send</span>
      </div>
    </form>
  </section>;
}
