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

export function BoardChat({ snapshot, selected, refresh }: {
  snapshot: Snapshot;
  selected?: Task;
  refresh: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState<Message[]>([]);
  const [reply, setReply] = useState<Reply>();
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
    const next: Message[] = [...messages, { role: "user", text: draft.trim() }];
    setBusy(true);
    setError("");
    setReply(undefined);
    setMessages(next);
    setDraft("");
    try {
      const result = await boardChat(project, { ...scope, selected: selected?.id, messages: next.slice(-12) });
      setMessages([...next, { role: "assistant", text: result.message }]);
      setReply(result);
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
        if (action === "run") {
          await harnessCommand(project, id, { ...scope, expected_version: version, action: "repository", harness: "codex" });
        } else {
          await applyTaskAction(project, id, { ...scope, expected_version: version,
            ...(action === "codex" ? { action: "set_harness", harness: "codex" } : { action }) });
        }
      }
      if (id) refresh(id);
      setMessages(previous => [...previous, { role: "assistant",
        text: run || action === "run" ? "Codex started. Follow progress on the task card." : `Board updated · ${result.title}` }]);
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
          setMessages([]); setReply(undefined); setError(""); setDraft("");
        }}>New chat</button>
        <button type="button" aria-label="Close board chat" onClick={() => setOpen(false)}>×</button>
      </header>
      <div className="chat-log" role="log" ref={log}>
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
        </div>)}
        {busy && <p role="status">Working…</p>}
        {reply && <small>Loaded skills · {reply.skills.join(", ") || "None"}</small>}
        {reply && reply.action !== "none" && <div className="chat-proposal">
          <strong>{reply.title}</strong>
          {reply.task_id && <code>{reply.task_id.slice(0, 8)}</code>}
          {reply.acceptance.map((text, i) => <p key={i}>{text}</p>)}
          {reply.action === "create" && <p>Create a Codex task with up to three attempts.</p>}
          {(reply.action === "run" || reply.action === "create") && <p>Running shares eligible files with Codex, installs public dependencies and runs isolated checks with up to four repairs. Review before commit.</p>}
          {reply.action === "create" && <button type="button" className="chat-run"
            onClick={() => void confirm(reply, true)}>Create and run</button>}
          <button type="button" onClick={() => void confirm(reply)}>{labels[reply.action]}</button>
          <button type="button" onClick={() => setReply(undefined)}>Dismiss</button>
        </div>}
        {error && <p role="alert" className="inline-error">{error}</p>}
      </div>
      <form onSubmit={e => { e.preventDefault(); void send(); }}>
        <small>Shares recent messages, branch tasks, selected run details and enabled skills with your Codex account.</small>
        {selected && <small>Selected · {selected.title} · {selected.execution_state}</small>}
        <textarea aria-label="Message Codex" placeholder="Message Codex…" rows={2} ref={input} value={draft}
          maxLength={4000} disabled={busy} onChange={e => setDraft(e.target.value)}
          onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault(); void send();
          } }} />
        <button disabled={busy || !draft.trim()}>Send</button>
      </form>
    </section>}
  </div>;
}
