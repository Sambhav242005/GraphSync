"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { branchOverview, plansFor } from "@/lib/client";
import type { components } from "@/lib/api.generated";
import { shortRef, type Snapshot } from "@/lib/workspace";

type Schema = components["schemas"];
type Overview = Schema["WorkspaceOverview"];
type Entry = Schema["QueueEntry"];
const checkout = {registered:"Registered", managed:"Managed", other:"Linked", none:"No checkout"};
const kinds = {A:"Added", M:"Modified", D:"Removed", R:"Renamed", T:"Type change"};

function Sha({hash}: {hash: string}) {
  return <code title={hash}>{hash.slice(0, 8)}</code>;
}

function Lanes({data, inspect}: {data: Overview; inspect: (snapshot: Snapshot) => void}) {
  return <section className="evidence-pane">
    <h2>Local branches</h2>
    <p>Counts are relative to {shortRef(data.integration_ref)}. Managed checkout status reflects the last recorded observation.</p>
    {data.branches_truncated && <p className="warning">Showing 100 branches. Choose another branch above to inspect it.</p>}
    <div className="lane-head" aria-hidden="true"><span>Branch and head</span><span>Checkout</span>
      <span>Ahead / behind</span><span>Graph</span><span>Task and integration</span></div>
    {data.branches.map(lane => {
      const {snapshot: item, dirty, overlay_generation} = lane;
      const selected = item.id === data.scope.id;
      return <article className="branch-lane" key={item.id}>
        <div>
          <button type="button" aria-label={"Inspect " + shortRef(item.ref)} aria-current={selected ? "true" : undefined}
            onClick={() => inspect(item)}>{shortRef(item.ref)}</button>
          <small><Sha hash={item.commit_sha}/>{lane.base_sha && <> · Base <Sha hash={lane.base_sha}/></>}</small>
        </div>
        <div>
          <span>{checkout[lane.checkout]}{dirty === null ? (lane.checkout === "none" ? "" : " · Unknown") :
            dirty ? " · Dirty" : " · Clean"}</span>
          {overlay_generation != null && <small>Generation {overlay_generation}</small>}
        </div>
        <span><b>Ahead / behind </b>{lane.ahead == null ? "Unknown" : lane.ahead + " / " + lane.behind}</span>
        <span><b>Graph </b>{item.graph_revision ? item.state + " · " + item.graph_revision : "Not indexed"}</span>
        <div>{lane.task_id ? <>
          {lane.title}
          <small>{lane.worker || "Worker"} · {lane.integration} · {shortRef(lane.target_ref!)}</small>
        </> : lane.snapshot.ref === data.integration_ref ? "Integration target" : "No assigned task"}</div>
      </article>;
    })}
    {data.detached_count > 0 && <p>Detached checkouts · {data.detached_count}</p>}
  </section>;
}

function Repair({row, project}: {row: Entry; project: string}) {
  const [open, setOpen] = useState(false);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [behavior, setBehavior] = useState("");
  const [error, setError] = useState("");
  async function save(event: FormEvent) {
    event.preventDefault();
    if (!behavior.trim() || busy) return;
    setBusy(true); setError("");
    try {
      const title = "Repair " + (row.title || "integration from " + shortRef(row.source_ref));
      await plansFor(project).save({
        requirements: "Resolve the blocked merge from " + row.source_sha.slice(0, 12) + ". " + behavior.trim(),
        max_attempts: 3, tasks: [{id:crypto.randomUUID(), harness:"codex", title:title.slice(0,200),
          target_ref:row.target_ref, planned_paths:[], dependency_ids:[], acceptance:[behavior.trim(),
            "Preserve existing behavior outside the requested change and verify the result on the target branch."]}]
      });
      setSaved(true);
    } catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  }
  if (saved) return <p role="status">Draft saved. <Link href={"/projects/" + project + "/plans"}>Review repair plan</Link></p>;
  if (!open) return <button type="button" onClick={() => setOpen(true)}>Draft repair</button>;
  return <form className="evidence-form unit-section" onSubmit={save}>
    <p>Describe the result Codex should implement on {shortRef(row.target_ref)}. Review and approve the draft in Plans before starting a run.</p>
    <label>Expected behavior<textarea required rows={3} maxLength={1500} disabled={busy} value={behavior}
      onChange={e => setBehavior(e.target.value)} /></label>
    {error && <p role="alert">{error}</p>}
    <div className="line-actions"><button type="submit" className="solid-action" disabled={!behavior.trim() || busy}>
      Save repair draft</button><button type="button" disabled={busy} onClick={() => setOpen(false)}>Cancel</button></div>
  </form>;
}

function MergeHistory({data}: {data: Overview}) {
  const project = data.scope.project_id;
  return <section className="evidence-pane worker-list">
    <h2>Merge queue</h2>
    {!data.queue.length && <p>No local merge candidates for this branch.</p>}
    {data.queue_truncated && <p>Showing the latest 100 candidates.</p>}
    {data.queue.map(row => <article key={row.id} className="merge-entry unit-section">
      <div className="evidence-row">
        <h3>{row.title || shortRef(row.source_ref) + " → " + shortRef(row.target_ref)}</h3>
        <strong className={row.state === "blocked" || !row.current ? "warning" : "fact-status"}>{row.state}</strong>
      </div>
      <p>{shortRef(row.source_ref)} <Sha hash={row.source_sha}/> → {shortRef(row.target_ref)} <Sha hash={row.expected_target_sha}/></p>
      {row.candidate_sha && <p>Candidate <Sha hash={row.candidate_sha}/> · {row.approved ? "Approved" : "No approval"}</p>}
      {row.exit_codes.length > 0 && <small>Check exit codes · {row.exit_codes.map(n => n ?? "Unknown").join(", ")}</small>}
      {row.reason && <p className="warning">{row.reason}</p>}
      {!row.current && row.state !== "published" && <p className="warning">
        This candidate is out of date. Review the current target and repeat verification.</p>}
      {row.candidate_sha && row.current && row.state !== "published" && <p><Link
        href={"/projects/" + project + "/verification?candidate=" + row.id + "&branch=" + encodeURIComponent(data.scope.ref)}>
        Inspect candidate checks</Link></p>}
      {row.task_id && <p><Link href={"/projects/" + project + "/board?task=" + row.task_id +
        "&branch=" + encodeURIComponent(row.target_ref)}>Open task</Link></p>}
      {row.state === "blocked" && row.current && <Repair row={row} project={project} />}
    </article>)}
  </section>;
}

function Comparison({diff, show, busy}: {diff: NonNullable<Overview["comparison"]>; show:(path:string) => void; busy:boolean}) {
  return <>
    <div className="evidence-row unit-section">
      <h3>{diff.ahead} ahead · {diff.behind} behind</h3>
      {diff.common_base && <small>Common base <Sha hash={diff.common_base} /></small>}
    </div>
    {diff.overlap === null ? <p>Could not establish a single common base.</p> :
      diff.overlap.length > 0 ? <p className="warning">Both branches changed {diff.overlap.join(", ")}.
        Only a merge check can confirm a conflict.</p> :
        !diff.overlap_truncated && <p>No shared path changes since the common base.</p>}
    {diff.overlap_truncated && <p className="warning">Some overlapping paths cannot be shown.</p>}
    {!!diff.commits.length && <details className="branch-commits">
      <summary>Recent commits unique to this branch ({diff.commits.length})</summary>
      {diff.commits.map(c => <p key={c.sha}><Sha hash={c.sha}/> · {new Date(c.timestamp * 1000).toLocaleString()}</p>)}
    </details>}
    <p>{diff.truncated ? "First 400 changes" : diff.files.length + " visible changes"}
      {diff.withheld > 0 && " · " + diff.withheld + " restricted or unsupported"}</p>
    <div className="branch-files">
      {diff.files.map(file => <button key={file.path} type="button" aria-label={"View diff for " + file.path}
        aria-pressed={file.path === diff.path} disabled={busy || file.status === "T"} onClick={() => show(file.path)}>
        <span>{file.former_path && file.former_path + " → "}{file.path}</span>
        <small>{kinds[file.status]}</small>
      </button>)}
    </div>
    {diff.patch && <pre className="branch-patch" aria-label="Committed changes" tabIndex={0}>{diff.patch.split("\n").map((line, i) =>
      <span key={i} data-kind={line[0]}>{line + "\n"}</span>)}</pre>}
  </>;
}

export function Branches({snapshot, snapshots, inspect}: {
  snapshot: Snapshot; snapshots: Snapshot[]; inspect: (snapshot: Snapshot) => void;
}) {
  const [comparison, setComparison] = useState("");
  const [path, setPath] = useState("");
  const [data, setData] = useState<Overview>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [reload, refresh] = useState(0);
  const target = snapshots.find(item => item.id === comparison);
  useEffect(() => {
    const controller = new AbortController();
    setBusy(true); setError("");
    branchOverview(snapshot, target, path, controller.signal)
      .then(value => { if (!controller.signal.aborted) setData(value); })
      .catch(reason => { if (!controller.signal.aborted) {
        setError(reason.message);
        if (!path || reason.status !== 403) setData(undefined);
      }})
      .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, [snapshot, target, path, reload]);
  const diff = data?.comparison;
  return <div className="evidence-column branch-inspector">
    {data && <Lanes data={data} inspect={inspect} />}
    <div className="evidence-grid">
      <section className="evidence-pane">
        <div className="evidence-row">
          <h2>Compare commits</h2>
          <button type="button" disabled={busy} onClick={() => refresh(n => n + 1)}>Refresh comparison</button>
        </div>
        <p>View changes from the comparison target to {shortRef(snapshot.ref)}. Local edits are excluded.</p>
        <label>Compare against
          <select value={comparison} onChange={e => {setPath(""); setComparison(e.target.value);}}>
            <option value="">Choose a target branch</option>
            {snapshots.filter(s => s.id !== snapshot.id).map(s => <option key={s.id} value={s.id}>
              {shortRef(s.ref)} · {s.commit_sha.slice(0,8)}</option>)}
          </select>
        </label>
        {busy && <p role="status">Reading commits…</p>}
        {error && <p role="alert">{error}</p>}
        {diff && diff.target.id === comparison && <Comparison busy={busy} diff={diff.path === path ? diff :
          {...diff, path:null, patch:null}} show={next => {setPath(next); if (next === path) refresh(n => n + 1);}} />}
      </section>
      {data && <MergeHistory data={data} />}
    </div>
  </div>;
}
