"use client";

import { useEffect, useRef, useState } from "react";
import { applyTaskAction, boardChat, harnessCommand, plansFor } from "@/lib/client";
import type { components } from "@/lib/api.generated";
import { shortRef, type Snapshot, type Task } from "@/lib/workspace";

type Message = components["schemas"]["Message"];
type Reply = components["schemas"]["ChatResult"];
const labels = {
  none: "", create: "Approve and create task", pause: "Pause task", resume: "Resume task",
  cancel: "Cancel task", retry: "Retry task", codex: "Select Codex", run: "Run Codex on repository",
};

const fallbackReasons: Record<string, string> = {
  provider_unconfigured: "local mode", provider_error: "model unavailable",
  provider_invalid: "invalid model response", invalid_selection: "invalid selection",
  sensitive_input: "restricted input", no_match: "model abstained",
  codex_abstained: "model abstained", input_limit: "context limit",
};

export function RoutingInfo({ trace }: { trace: components["schemas"]["RoutingTrace"] }) {
  const local = trace.reason.startsWith("ollama_");
  const reason = trace.reason.replace(/^ollama_/, "");
  const label = trace.mode === "model" ? (local ? "Local · " : "") + trace.model : trace.mode === "local" ? "local evidence" : "local fallback";
  const phase = trace.phase === "source" ? "Source lookup" : trace.phase === "chat" ? "Chat" : trace.phase === "repair" ? "Repair" : "Implementation";
  return <details className="routing-info">
    <summary>System 1 · {label} · {trace.route.replaceAll("_", " ")}</summary>
    <div>{phase} · {(trace.duration_ms / 1000).toFixed(2)} s</div>
    {trace.provider_tokens != null && <div>Routing tokens reported by {local ? "local Ollama" : "Codex"} · {trace.provider_tokens}</div>}
    {trace.mode === "fallback" && <div>Used local rules · {local && "Ollama · "}{fallbackReasons[reason] || "no valid selection"}</div>}
    <div>{trace.phase === "chat" ? "Tasks prioritized" : "Files prioritized"} · {trace.context_count}</div>
    {trace.skill_source && trace.phase !== "repair" && <div>Skill selection · {trace.skill_source === "local" ? "local rules" : trace.skill_source}</div>}
    {trace.phase === "work" && <div>Codex tools · {trace.tools.includes("read_source") ? "Read source" : "None"}</div>}
  </details>;
}

function previousMessages(key: string): Message[] {
  try {
    const raw = sessionStorage.getItem(key);
    if (!raw || raw.length > 120000) return [];
    const entries: unknown = JSON.parse(raw);
    if (!Array.isArray(entries) || entries.length > 12 || !entries.every(m =>
      m && ["user", "assistant"].includes(m.role) && typeof m.text === "string"
      && m.text.length > 0 && m.text.length <= 4000)) return [];
    return entries.map(({ role, text }) => ({ role, text }));
  } catch {
    return [];
  }
}

export function BoardChat({ snapshot, selected, refresh }: {
  snapshot: Snapshot;
  selected?: Task;
  refresh: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [repository, setRepository] = useState(false);
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<Reply>();
  const storageKey = "graphsync.chat.v1." + snapshot.project_id + "." + snapshot.id;
  const [messages, setMessages] = useState<Message[]>(() => previousMessages(storageKey));
  function remember(entries: Message[]) {
    setMessages(entries);
    try {
      if (entries.length) sessionStorage.setItem(storageKey, JSON.stringify(entries.slice(-12)));
      else sessionStorage.removeItem(storageKey);
    } catch {
      setError("Browser storage unavailable. Chat changes may be lost on reload.");
    }
  }
  const [reply, setReply] = useState<Reply>();
  const [decisions, setDecisions] = useState<Record<number, Reply["routing"]>>({});
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const log = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const project = snapshot.project_id;
  const scope = { snapshot_id: snapshot.id, ref: snapshot.ref, commit_sha: snapshot.commit_sha };

  useEffect(() => {
    if (open && log.current) log.current.scrollTop = log.current.scrollHeight;
    if (open && !busy) input.current?.focus();
  }, [open, messages, busy]);

  async function send() {
    if (!draft.trim() || busy) return;
    if (repository) {
      setQuestion(draft.trim());
      setAnswer(undefined);
      setBusy(true);
      setError("");
      try {
        const result = await boardChat(project, { ...scope, repository: true, layer: "auto",
          messages: [{ role: "user", text: draft.trim() }] });
        setAnswer(result);
        setDraft("");
      } catch (reason) {
        setError((reason as Error).message);
      } finally {
        setBusy(false);
      }
      return;
    }
    const next: Message[] = [...messages, { role: "user", text: draft.trim() }];
    setBusy(true);
    setError("");
    setReply(undefined);
    setMessages(next);
    setDraft("");
    try {
      const result = await boardChat(project, { ...scope, repository: false, layer: "auto", selected: selected?.id, messages: next.slice(-12) });
      remember([...next, { role: "assistant", text: result.message }]);
      setReply(result);
      setDecisions(prev => ({ ...prev, [next.length]: result.routing }));
    } catch (reason) {
      setMessages(messages);
      setDraft(draft);
      setError((reason as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function confirm(result: Reply, run = false) {
    if (busy) return;
    setBusy(true);
    setError("");
    setReply(undefined);
    let created: string | undefined;
    try {
      const { action, version } = result;
      let id = result.task_id;
      if (action === "create") {
        id = crypto.randomUUID();
        const plans = plansFor(project);
        const plan = await plans.save({ requirements: result.title, max_attempts: 3, tasks: [{
          id, title: result.title, acceptance: result.acceptance, harness: "codex",
          target_ref: snapshot.ref, dependency_ids: [], planned_paths: [],
        }] });
        const started = await plans.start(await plans.approve(plan));
        const task = started.tasks.find(t => t.id === id);
        if (!task) throw new Error("Refresh the board to check the new task.");
        created = task.id;
        if (run) {
          await harnessCommand(project, task.id, { ...scope, expected_version: task.version,
            action: "repository", harness: "codex" });
        }
      } else if (id && version && action !== "none") {
        if (action === "cancel" && result.active_run) {
          await harnessCommand(project, id, { ...scope, expected_version: version, action: "stop", harness: "codex" });
        } else if (action === "run") {
          await harnessCommand(project, id, { ...scope, expected_version: version, action: "repository", harness: "codex" });
        } else {
          await applyTaskAction(project, id, { ...scope, expected_version: version,
            ...(action === "codex" ? { action: "set_harness", harness: "codex" } : { action }) });
        }
      }
      if (id) refresh(id);
      remember([...messages, { role: "assistant",
        text: action === "cancel" && result.active_run ? "Stop requested. Check the card for confirmation." :
          run || action === "run" ? "Codex started. Follow progress on the task card." : `Board updated · ${result.title}` }]);
    } catch (reason) {
      if (created) refresh(created);
      setError((created ? "Task created. Check its status before retrying. " : "") + (reason as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <div className="board-chat">
    <button type="button" className="chat-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
      {open ? "Close chat" : "Chat with Codex"}
    </button>
    {open && <section className="chat-panel" aria-label="Board chat" onKeyDown={e => {
      if (e.key === "Escape") setOpen(false);
    }}>
      <header><strong>Codex</strong><span>{shortRef(snapshot.ref)}</span>
        <button type="button" disabled={busy} onClick={() => {
          if (repository) {
            setQuestion(""); setAnswer(undefined); setDraft(""); setError("");
            return;
          }
          setError(""); remember([]); setDecisions({}); setReply(undefined); setDraft("");
        }}>New chat</button>
        <button type="button" aria-label="Close board chat" onClick={() => setOpen(false)}>×</button>
      </header>
      <div className="chat-log" role="log" ref={log}>
        {repository ? <div className="source-answer">
          <h3>Ask about code</h3>
          <small>Read only · {shortRef(snapshot.ref)} at {snapshot.commit_sha.slice(0, 10)}</small>
          {question ? <div className="chat-entry" data-role="user"><p>{question}</p></div> :
            <p>Ask how a function works or where a feature is implemented. Include a file or symbol for a closer match.</p>}
          {answer && <>
            <p>{answer.message}</p>
            {answer.findings.map(item => <details key={item.evidence_id}>
              <summary>{item.label} · {item.status}</summary>
              <small>{item.visibility === "project" ? "Project" : "Revision"} · Evidence {item.evidence_id.slice(0, 12)}</small>
              <p>{item.text}</p>
            </details>)}
            {answer.sources.map(source => <details key={source.evidence_id}>
              <summary>{source.path} · lines {source.start}–{source.end}</summary>
              <pre tabIndex={0}>{source.excerpt}</pre>
            </details>)}
            <RoutingInfo trace={answer.routing} />
          </>}
        </div> : <>
        {!messages.length && <div className="chat-intro">
          <h3>What should we work on?</h3>
          <p>Ask a question or propose a board change. You confirm each action.</p>
          {[...(selected?.harness === "codex" && ["paused", "running", "completed"].includes(selected.execution_state)
            ? ["What happened on the selected task?"] : []),
            "What’s ready on this branch?", "Create a task to improve test coverage"].map(text =>
            <button key={text} type="button" onClick={() => { setDraft(text); input.current?.focus(); }}>{text}</button>)}
        </div>}
        {messages.map((m, i) => <div className="chat-entry" key={i} data-role={m.role}>
          <strong>{m.role === "user" ? "You" : "Codex"}</strong><p>{m.text}</p>
          {decisions[i] && <RoutingInfo trace={decisions[i]} />}
        </div>)}
        {reply && <small>Loaded skills · {reply.skills.join(", ") || "None"}</small>}
        {reply && reply.action !== "none" && <div className="chat-proposal">
          <strong>{reply.title}</strong>
          {reply.task_id && <code>{reply.task_id.slice(0, 8)}</code>}
          {reply.acceptance.map((text, i) => <p key={i}>{text}</p>)}
          {reply.action === "create" && <p>Create a Codex task with up to three attempts.</p>}
          {(reply.action === "run" || reply.action === "create") && <p>Running shares eligible files with Codex, saves a local thread for recovery, installs public dependencies and runs isolated checks with up to four repairs. Review before commit.</p>}
          {reply.action === "create" && <button type="button" className="chat-run"
            onClick={() => void confirm(reply, true)}>Create and run</button>}
          <button type="button" onClick={() => void confirm(reply)}>{labels[reply.action]}</button>
          <button type="button" onClick={() => setReply(undefined)}>Dismiss</button>
        </div>}
        </>}
        {busy && <p role="status">{repository ? "Checking committed source…" : "Working…"}</p>}
        {error && <p role="alert" className="inline-error">{error}</p>}
      </div>
      <form onSubmit={e => { e.preventDefault(); void send(); }}>
        <label className="source-mode"><input type="checkbox" checked={repository} disabled={busy}
          onChange={e => { setRepository(e.target.checked); setError(""); }} />
          Ask about code</label>
        {repository ? <small>Each question indexes this revision as needed and shares up to four source excerpts with Codex. Board actions are disabled.</small> : <>
        <small>This tab remembers 12 messages per revision. New chat clears them.</small>
        <small>Codex receives your message, task details and relevant enabled skills. Open System 1 below a reply to see how it was routed.</small>
        {selected && <small>Selected · {selected.title} · {selected.execution_state}</small>}
        </>}
        <textarea aria-label="Message Codex" placeholder={repository ? "Ask a source question…" : "Message Codex…"} rows={2} ref={input} value={draft}
          maxLength={4000} disabled={busy} onChange={e => setDraft(e.target.value)}
          onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault(); void send();
          } }} />
        <button disabled={busy || !draft.trim()}>Send</button>
      </form>
    </section>}
  </div>;
}
