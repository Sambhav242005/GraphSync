"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { workerAccess } from "@/lib/client";
import type { Snapshot } from "@/lib/workspace";
import "./permissions.css";

type View = Awaited<ReturnType<typeof workerAccess>>;
type Limits = View["limits"];
type Grant = View["grants"][number];
type Command = Parameters<typeof workerAccess>[1];

const labels: Record<string, string> = {
  "repository-context": "Source excerpts",
  "read-source": "Read file tool",
  "request-source": "Request files",
  "project-skills": "Skill instructions",
};

function list(values: string[]) {
  return values.map(item => labels[item] || item).join(", ") || "None recorded";
}

function WorkerGrant({ grant, disabled, revoke }: {grant: Grant; disabled: boolean; revoke: () => void}) {
  const status = grant.status[0].toUpperCase() + grant.status.slice(1);
  return <article className="grant-row">
    <header>
      <div><h3>{grant.title}</h3><small>Task {grant.task.slice(0, 8)} · Attempt {grant.attempt.slice(0, 8)}</small></div>
      <span className="grant-state" data-state={grant.status}>{status}</span>
    </header>
    <p>{grant.reads} of {grant.read_limit} extra reads · Policy v{grant.policy_version}</p>
    <details>
      <summary>Grant details</summary>
      <dl>
        <dt>Selected</dt><dd>{list(grant.selected)}</dd>
        <dt>Granted</dt><dd>{list(grant.granted)}</dd>
        <dt>Exposed</dt><dd>{list(grant.exposed)}</dd>
        <dt>Used</dt><dd>{list(grant.used)}</dd>
        <dt>Reason</dt><dd>{grant.reason.replaceAll("_", " ")}</dd>
        <dt>Expires</dt><dd>{new Date(grant.expires_at).toLocaleString()}</dd>
        <dt>Denials</dt><dd>{grant.denials.map(d => d.replaceAll("_", " ")).join(", ") || "None"}</dd>
        <dt>Grant ID</dt><dd><code>{grant.id}</code></dd>
        {Object.entries(grant.skills).length > 0 && <>
          <dt>Skill versions</dt><dd>{Object.entries(grant.skills).map(([path, hash]) =>
            <div key={path}>{path} <code title={hash}>{hash.slice(0, 12)}</code></div>)}</dd>
        </>}
      </dl>
      <small>Exposed means sent with an accepted turn. Used records accepted context and file requests.
        Codex decides whether to follow skill instructions.</small>
    </details>
    {grant.status === "active" && <button type="button" className="revoke" disabled={disabled} onClick={revoke}>
      Revoke access</button>}
  </article>;
}

function LimitsEditor({ view, save, busy }: {
  view: View; save: (limits: Limits, version: number) => void; busy: boolean;
}) {
  const [editing, setEditing] = useState<{limits: Limits; version: number}>();
  const draft = editing?.limits ?? view.limits;
  const version = editing?.version ?? view.version;
  const changed = JSON.stringify(draft) !== JSON.stringify(view.limits);
  function setDraft(limits: Limits) {
    setEditing(JSON.stringify(limits) === JSON.stringify(view.limits) ? undefined : {limits, version});
  }
  function submit(e: FormEvent) {
    e.preventDefault();
    if (changed && !busy && window.confirm(
      "Apply these permissions to every branch of this project? This clears all pending worker approvals (" +
      view.pending + " currently queued)."
    )) save(draft, version);
  }
  return <section aria-labelledby="policy-title" className="permission-card">
    <header><h2 id="policy-title">Project policy</h2><span className="policy-version">Version {view.version}</span></header>
    <form onSubmit={submit}>
      <label className="permission-toggle">
        <input type="checkbox" checked={draft.enabled} onChange={e => setDraft({
          ...draft, enabled:e.target.checked, extra_reads:Number.isNaN(draft.extra_reads) ? view.limits.extra_reads : draft.extra_reads,
          minutes:Number.isNaN(draft.minutes) ? view.limits.minutes : draft.minutes
        })} />
        <span>Allow Codex repository access<small>Run tasks and answer questions from committed source.</small></span>
      </label>
      <label className="permission-toggle">
        <input type="checkbox" checked={draft.skills} disabled={!draft.enabled}
          onChange={e => setDraft({...draft, skills:e.target.checked})} />
        <span>Include enabled skills<small>Share relevant, reviewed project instructions in runs and chat.</small></span>
      </label>
      <div className="permission-limits">
        <label>Extra file reads<input type="number" min={0} max={24} required disabled={!draft.enabled}
          value={Number.isNaN(draft.extra_reads) ? "" : draft.extra_reads}
          onChange={e => setDraft({...draft, extra_reads:e.target.valueAsNumber})} /></label>
        <label>Run time (minutes)<input type="number" min={5} max={40} required disabled={!draft.enabled}
          value={Number.isNaN(draft.minutes) ? "" : draft.minutes}
          onChange={e => setDraft({...draft, minutes:e.target.valueAsNumber})} /></label>
      </div>
      <small>Allow 0–24 requests beyond supplied excerpts. The 5–40 minute limit includes repairs, recovery and questions.</small>
      <div className="permission-actions">
        <button className="save-policy" type="submit" disabled={!changed || busy}>Save permissions</button>
        {editing && version !== view.version && <button type="button" onClick={() => setEditing(undefined)}>
          Load version {view.version}</button>}
        <small>Applies to all branches</small>
      </div>
    </form>
    <details>
      <summary>Policy history</summary>
      {view.history.map(item => <div key={item.version} className="policy-entry">
        <strong>Version {item.version}</strong><small>{new Date(item.created_at).toLocaleString()}</small>
        <p>{item.limits.enabled ?
          item.limits.extra_reads + " reads · " + item.limits.minutes + " min · Skills " + (item.limits.skills ? "on" : "off")
          : "Repository access disabled"}</p>
      </div>)}
    </details>
  </section>;
}

export function Permissions({ snapshot }: {snapshot: Snapshot}) {
  const [view, setView] = useState<View>();
  const [tools, setTools] = useState<View["tools"]>([]);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [refresh, setRefresh] = useState(0);
  const active = useRef<AbortController | null>(null);
  const {project_id, id, ref, commit_sha} = snapshot;
  useEffect(() => {
    if (busy || error) return;
    const ctl = new AbortController();
    active.current = ctl;
    let timer: number;
    async function load() {
      try {
        const data = await workerAccess(project_id, {action:"inspect", snapshot_id:id, ref, commit_sha}, ctl.signal);
        if (ctl.signal.aborted) return;
        setView(data);
        timer = window.setTimeout(load, 5000);
      } catch (failure) {
        if (!ctl.signal.aborted) setError((failure as Error).message);
      }
    }
    void load();
    return () => { ctl.abort(); window.clearTimeout(timer); };
  }, [project_id, id, ref, commit_sha, busy, error, refresh]);
  useEffect(() => () => active.current?.abort(), []);

  async function submit(input: Omit<Command, "snapshot_id" | "ref" | "commit_sha">) {
    active.current?.abort();
    const ctl = active.current = new AbortController();
    setBusy(input.action);
    setNotice("");
    try {
      const data = await workerAccess(project_id, {...input, snapshot_id:id, ref, commit_sha}, ctl.signal);
      if (ctl.signal.aborted) return;
      setView(data);
      if (input.action === "probe") setTools(data.tools);
      if (input.action === "update") {
        setRefresh(value => value + 1);
        setNotice("Permissions saved for this project. Pending approvals were cleared.");
      }
      if (input.action === "revoke") setNotice("Access revoked. A step already underway may finish.");
    } catch (failure) {
      if (!ctl.signal.aborted) setError((failure as Error).message);
    } finally {
      if (!ctl.signal.aborted) setBusy("");
    }
  }

  if (error) return <div className="empty-panel failure">
    <div role="alert"><h2>Permissions unavailable</h2><p>{error}</p></div>
    <button onClick={() => {setError("");setNotice("");setView(undefined);setRefresh(n => n + 1);}}>Reload permissions</button>
  </div>;
  if (!view) return <div role="status" className="empty-panel">Loading permissions…</div>;

  return <>
    {notice && <p className="permission-notice" role="status">{notice}</p>}
    <div className="permission-layout">
      <div>
        <LimitsEditor key={refresh} view={view} busy={!!busy}
          save={(limits, version) => void submit({action:"update", limits, expected_version:version})} />
        <section className="permission-card" aria-label="Local tools">
          <header><h2>Local tools</h2><button disabled={!!busy} onClick={() => void submit({action:"probe"})}>
            {busy === "probe" ? "Checking…" : "Check local tools"}</button></header>
          {tools.length ? <div role="status">{tools.map(tool => <div key={tool.name} className="tool-health">
            <strong>{tool.name}{tool.version && " " + tool.version}</strong>
            <span data-ready={tool.available}>{tool.detail}</span>
          </div>)}</div> : <p>Check Codex sign-in and the Docker engine on this computer.</p>}
        </section>
      </div>
      <section className="permission-card" aria-labelledby="grants-title">
        <header><h2 id="grants-title">Worker grants</h2><code>{commit_sha.slice(0, 10)}</code></header>
        <p>Latest 100 grants for this branch at the selected commit. Updates every five seconds.</p>
        {view.grants.length ? view.grants.map(grant =>
          <WorkerGrant key={grant.id} grant={grant} disabled={!!busy} revoke={() => {
            if (window.confirm("Revoke access for “" + grant.title + "”? This ends the current attempt on its next check."))
              void submit({action:"revoke", grant_id:grant.id});
          }} />) : <div className="no-grants">
            <h3>No worker grants on this revision</h3>
            <p>Start a Codex repository run from the task board to see its permissions here.</p>
          </div>}
        <details className="permission-boundaries">
          <summary>What workers can access</summary>
          <p>Workers receive the task, a filtered file list and bounded source excerpts. They can request
            eligible files and propose edits. GraphSync runs the checks in Docker.</p>
          <p>Direct shell, network, MCP servers and remote publishing are disabled for Codex. You approve
            each commit and merge. Revocation stops future access and cannot recall content already shared.</p>
        </details>
      </section>
    </div>
  </>;
}
