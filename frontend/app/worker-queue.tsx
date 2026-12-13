"use client";

import { useEffect, useRef, useState } from "react";
import { workerQueue } from "@/lib/client";
import { shortRef, type Snapshot } from "@/lib/workspace";

type View = Awaited<ReturnType<typeof workerQueue>>;
const labels = {
  available: "Available", running: "Running", waiting: "Waiting for dependencies",
  question: "Answer on task card", scheduled: "Scheduled", recovering: "Recovering", blocked: "Blocked",
};

export function WorkerQueue({ snapshot, runId }: { snapshot: Snapshot; runId: string }) {
  const [open, setOpen] = useState(false);
  const [all, setAll] = useState(false);
  const [view, setView] = useState<View>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [refresh, setRefresh] = useState(0);
  const read = useRef<AbortController | null>(null);
  const { id, ref, commit_sha, project_id } = snapshot;
  const scope = { snapshot_id: id, ref, commit_sha, run_id: runId || null, all_branches: all };

  useEffect(() => {
    if (!open || busy) return;
    const controller = new AbortController();
    read.current = controller;
    let timer: number;
    const load = async () => {
      try {
        const current = await workerQueue(project_id, { snapshot_id: id, ref, commit_sha,
          run_id: runId || null, all_branches: all, action: "inspect" }, controller.signal);
        if (controller.signal.aborted) return;
        setView(current);
        setError("");
        timer = window.setTimeout(load, 5000);
      } catch (reason) {
        if (!controller.signal.aborted) {
          setError((reason as Error).message);
          setView(undefined);
        }
      }
    };
    void load();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [open, busy, all, runId, project_id, id, ref, commit_sha, refresh]);

  const items = view?.items ?? [];
  const available = items.filter(t => t.status === "available").length;
  const queued = items.filter(t => ["waiting", "scheduled", "blocked"].includes(t.status)).length;
  async function submit(action: "schedule" | "clear") {
    if (!view || busy) return;
    if (action === "schedule" && !window.confirm(
      `Schedule ${available} Codex tasks on ${all ? "all listed project branches" : shortRef(ref)}? Each task can start once in the next 24 hours.`
    )) return;
    read.current?.abort();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      setView(await workerQueue(project_id, { ...scope, action, expected: view.revision }));
      setNotice(action === "schedule" ? "Schedule saved. You can leave the board." :
        "Queue cleared. Running tasks continue until stopped on their cards.");
    } catch (reason) {
      setNotice((reason as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <section className="worker-queue" aria-label="Codex worker queue">
    <button type="button" aria-expanded={open} className="queue-toggle"
      onClick={() => { setNotice(""); setOpen(!open); }}>Codex workers <span>{open ? "Hide queue" : "View queue"}</span></button>
    {open && <div className="queue-body">
      <div className="queue-tools">
        <strong>Up to 2 workers · {runId ? "Selected run" : "All runs"}</strong>
        <label><input type="checkbox" disabled={busy} checked={all} onChange={e => {
          setView(undefined); setAll(e.target.checked); setNotice(""); setError("");
        }} /> Include all project branches</label>
      </div>
      <p>Schedule the available Codex tasks below for the next 24 hours. Workers wait for dependencies.
        Two independent tasks can share a starting commit. Review both proposals before merging them one at a time.
        The board status filter does not limit this list.</p>
      {error && <div role="alert" className="inline-error">{error} <button onClick={() => setRefresh(v => v + 1)}>Reload queue</button></div>}
      {!error && !view && <p role="status">Loading tasks…</p>}
      {view && (items.length ? <ul tabIndex={0} aria-label="Worker tasks">
        {items.map(item => <li key={item.id}>
          <div><strong>{item.title}</strong><small>{shortRef(item.ref)} · {item.id.slice(0, 8)}</small></div>
          <span data-status={item.status}>{labels[item.status]}</span>
          {item.reason && <small className="inline-error">{item.reason}</small>}
        </li>)}
      </ul> : <p>No pending or running Codex tasks in this scope.</p>)}
      {available > 0 && <p>Each run uses your signed-in account, eligible committed files and enabled skills.
        Codex saves local threads for recovery. Docker installs public dependencies and runs isolated checks.
        You review changes before commit and merge.</p>}
      <div className="queue-tools">
        {available > 0 && <button className="queue-start" disabled={busy} type="button"
          onClick={() => void submit("schedule")}>Schedule {available} {available === 1 ? "task" : "tasks"}</button>}
        {queued > 0 && <button disabled={busy} type="button" onClick={() => void submit("clear")}>Clear queue</button>}
        {notice && <small role="status">{notice}</small>}
      </div>
    </div>}
  </section>;
}
