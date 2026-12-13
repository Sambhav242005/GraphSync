"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { verification, verificationArtifact } from "@/lib/client";
import type { components } from "@/lib/api.generated";
import { projectIdPattern, shortRef, type Snapshot } from "@/lib/workspace";

type Schema = components["schemas"];
type View = Schema["VerificationHistory"];
type RecordItem = Schema["VerificationRun"];
type Device = Schema["PreviewFrame"]["device"];
type Selection = { candidate?: string; attempt?: string };
const devices = { desktop: "Desktop", tablet: "Tablet", mobile: "Mobile" };
const phases = {proposal:"Proposal", branch:"Reviewed branch", candidate:"Merge candidate",
  revision:"Revision", preview:"Preview only"};
const states = {passed:"Passed", failed:"Failed", blocked:"Blocked", captured:"Captured"};
const name = (item: RecordItem) => [phases[item.phase], item.turn && "Turn " + item.turn,
  item.title, new Date(item.created_at).toLocaleString()].filter(Boolean).join(" · ");

function Artifact({ view, item, id, candidate, device }: {
  view:View; item:RecordItem; id:string; candidate?:string; device?:Device;
}) {
  const [result, setResult] = useState<Schema["VerificationArtifact"]>();
  const [error, setError] = useState("");
  const [reload, refresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setResult(undefined); setError("");
    verificationArtifact(view, item.id, id, device ? "png" : "log", controller.signal, candidate)
      .then(data => {if (!controller.signal.aborted) setResult(data);})
      .catch(reason => {if (!controller.signal.aborted) setError(reason.message);});
    return () => controller.abort();
  }, [view, item.id, id, device, candidate, reload]);
  if (error) return <div><p role="alert">{error}</p>
    <button type="button" onClick={() => refresh(n => n+1)}>Retry artifact</button></div>;
  if (!result || result.id !== id) return <p role="status">Loading {device ? "capture" : "log"}…</p>;
  if (device) return <div className="ver-image">
    <img src={"data:image/png;base64," + result.content}
      alt={devices[device] + " preview of " + shortRef(view.revision.ref) + " at " + item.commit_sha.slice(0,10)}
      onError={() => setError("Unable to display the recorded image.")} />
  </div>;
  return <pre tabIndex={0} className="check-log" aria-label="Command output">{result.content}</pre>;
}

function Commands({view, item, candidate}: {view:View; item:RecordItem; candidate?:string}) {
  const [open, show] = useState("");
  return <section className="evidence-pane check-list">
    <div className="evidence-row">
      <h2>{phases[item.phase]}</h2>
      <strong className="verification-state" data-state={item.state}>{states[item.state]}</strong>
    </div>
    {item.title && <p>{item.title}</p>}
    <p>{new Date(item.created_at).toLocaleString()}{item.turn && " · Turn " + item.turn}</p>
    {item.phase === "proposal" && <p>Includes proposed edits to the selected commit. Integration is still separate.</p>}
    {item.reused_from && <p>Matching input hashes confirmed. Results are from the checked proposal.</p>}
    {item.problem && <p className="warning">{item.problem}</p>}
    {item.steps.map((step, i) => <article className="unit-section" key={i}>
      <div className="evidence-row">
        <h3>{step.kind[0].toUpperCase() + step.kind.slice(1)}</h3>
        <strong className="verification-state" data-state={step.exit_code === 0 ? "passed" : "failed"}>
          {step.exit_code === null ? "Unavailable" : "Exit " + step.exit_code}</strong>
      </div>
      <code className="check-command">{step.label}</code>
      {step.duration_ms != null && <small>{(step.duration_ms/1000).toFixed(2)} seconds</small>}
      {(step.redacted || step.truncated) && <small>{[step.redacted && "Sensitive or control characters masked",
        step.truncated && "Output limited"].filter(Boolean).join(" · ")}</small>}
      {step.artifact_id && <button type="button" aria-expanded={open === step.artifact_id}
        aria-label={(open === step.artifact_id ? "Hide" : "Show") + " log for " + step.label}
        onClick={() => show(open === step.artifact_id ? "" : step.artifact_id!)}>
        {open === step.artifact_id ? "Hide log" : "Show log"}</button>}
      {step.artifact_id && step.artifact_id === open && <Artifact view={view} item={item}
        id={step.artifact_id} candidate={candidate} />}
    </article>)}
    <details className="unit-section">
      <summary>Revision and evidence hashes</summary>
      <p>Git commit <code>{item.commit_sha}</code></p>
      <p>Check inputs <code>{item.inputs}</code></p>
      <p>Record <code>{item.id}</code></p>
      {item.reused_from && <p>Source run <code>{item.reused_from}</code></p>}
      {item.steps.map((s,i) => <div key={i}>
        {s.output_sha256 && <p>Output {i+1} <code>{s.output_sha256}</code></p>}
        {s.image && <p>Runner <code>{s.image}</code></p>}
      </div>)}
    </details>
  </section>;
}

function Frame({ view, item, device, candidate }: {view:View; item:RecordItem; device:Device; candidate?:string}) {
  const frame = item.frames.find(f => f.device === device);
  return <div className="capture-frame">
    <div className="evidence-row"><h3>{shortRef(view.revision.ref)} · {item.commit_sha.slice(0,8)}</h3>
      {frame && <small>{frame.width} × {frame.height}</small>}</div>
    {frame ? <>
      <Artifact key={frame.id} view={view} item={item} id={frame.id} candidate={candidate} device={device} />
      <small>Page errors · {frame.page_errors} &nbsp; Request errors · {frame.request_errors}</small>
    </> : <p className="empty-notice">No {devices[device].toLowerCase()} capture for this check.</p>}
  </div>;
}

function Compare({snapshot, device}: {snapshot:Snapshot; device:Device}) {
  const [other, setOther] = useState<View>();
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    verification(snapshot, controller.signal)
      .then(value => { if (!controller.signal.aborted) setOther(value); })
      .catch(reason => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [snapshot]);
  const item = other?.runs.find(r => r.phase !== "proposal" && r.frames.length);
  if (error) return <p role="alert">{error}</p>;
  if (!other) return <p role="status">Loading comparison…</p>;
  return item ? <Frame view={other} item={item} device={device}/> :
    <p>No recorded preview for this commit. Select it above to run checks.</p>;
}

function Captures({view, item, snapshots, candidate}: {
  view:View; item:RecordItem; snapshots:Snapshot[]; candidate?:string;
}) {
  const [device, choose] = useState<Device>("desktop");
  const [other, compare] = useState("");
  const selection = snapshots.find(s => s.id === other);
  return <section className="evidence-pane">
    <div className="evidence-row">
      <h2>Browser preview</h2>
      {!!item.frames.length && <div className="level-toggle" role="group" aria-label="Screen size">
        {(Object.keys(devices) as Device[]).map(key =>
          <button key={key} type="button" aria-pressed={device === key} onClick={() => choose(key)}>{devices[key]}</button>)}
      </div>}
    </div>
    {item.frames.length ? <>
      <p>Captured by Chromium in the isolated project container.</p>
      <Frame view={view} item={item} device={device} candidate={candidate} />
      <label className="unit-section">Compare with a committed preview
        <select value={other} onChange={e => compare(e.target.value)}>
          <option value="">No comparison</option>
          {snapshots.filter(s => s.id !== view.revision.id || item.phase === "proposal").map(s =>
            <option key={s.id} value={s.id}>{shortRef(s.ref)} · {s.commit_sha.slice(0,8)}</option>)}
        </select>
      </label>
      {selection && <Compare key={selection.id} snapshot={selection} device={device} />}
    </> : <p className="empty-notice">
      {item.state === "failed" ? "Checks failed before a preview could be captured." :
        item.steps.some(s => s.kind === "preview") ? "The page could not be captured safely." :
        "No web preview is available for this run."}
    </p>}
  </section>;
}

export function Verification({snapshot,snapshots}: {snapshot:Snapshot; snapshots:Snapshot[]}) {
  const [view, setView] = useState<View>();
  const [selection, setSelection] = useState<Selection>();
  const [which, choose] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [revision, refresh] = useState(0);
  useEffect(() => {
    const url = new URL(window.location.href);
    const candidate = url.searchParams.get("candidate"), attempt = url.searchParams.get("attempt");
    setSelection({candidate: candidate && projectIdPattern.test(candidate) ? candidate : undefined,
      attempt:attempt && projectIdPattern.test(attempt) ? attempt : undefined});
  }, []);
  useEffect(() => {
    if (!selection) return;
    const controller = new AbortController();
    let timer: number | undefined;
    async function read() {
      try {
        const value = await verification(snapshot, controller.signal, selection);
        if (controller.signal.aborted) return;
        setView(value); setError("");
        if (value.activity) timer = window.setTimeout(read, 1800);
      } catch (reason) { if (!controller.signal.aborted) setError((reason as Error).message); }
    }
    void read();
    return () => {controller.abort(); window.clearTimeout(timer);};
  }, [snapshot,selection,revision]);
  async function run() {
    if (busy || view?.activity) return;
    setBusy(true); setError("");
    try {
      const result = await verification(snapshot, new AbortController().signal,{start:true});
      choose(""); setView(result); refresh(n => n + 1);
    } catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  }
  const {attempt, candidate} = selection || {};
  const items = view?.runs.filter(r => !attempt || r.attempt_id === attempt);
  const item = items?.find(r => r.id === which) ?? items?.[0];
  return <div className="evidence-column">
    <section className="evidence-pane">
      <div className="evidence-row">
        <h2>{candidate ? "Candidate checks" : attempt ? "Task checks" : "Revision checks"}</h2>
        <div className="line-actions">
          {candidate || attempt ? <Link className="back-to-revision" href={"/projects/" + snapshot.project_id + "/verification"}
            onClick={() => {setSelection({}); setView(undefined); choose("");}}>View all revision checks</Link> :
            <button type="button" className="solid-action" disabled={busy || !!view?.activity || !view || !!error}
              onClick={() => void run()}>Run checks and preview</button>}
          <button type="button" onClick={() => refresh(n => n+1)} disabled={busy}>Refresh checks</button>
        </div>
      </div>
      {!candidate && !attempt && <p>Uses committed files and supported project scripts in Docker.
        Dependency setup may contact public registries. Local edits are excluded.</p>}
      {error && <p role="alert">{error}</p>}
      {(view?.activity || busy || (!view && !error)) && <p role="status">
        {view?.activity || (busy ? "Starting verification…" : "Loading results…")}</p>}
      {!error && !busy && !view?.activity && view && !item &&
        <p className="empty-notice">No checks recorded at this revision.</p>}
      {item && <label className="verification-select">Recorded run
        <select value={item.id} onChange={e => choose(e.target.value)}>
          {items?.map(r => <option key={r.id} value={r.id}>{name(r)} · {states[r.state]}</option>)}
        </select></label>}
      {view?.truncated && <small>Showing the most recent 50 runs.</small>}
    </section>
    {!error && item && view && <div key={item.id} className="evidence-grid verification-grid">
      <Captures view={view} item={item} snapshots={snapshots} candidate={candidate}/>
      <Commands view={view} item={item} candidate={candidate}/>
    </div>}
  </div>;
}
