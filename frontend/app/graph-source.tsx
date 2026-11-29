"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { commitGraphEdit, previewGraphEdit, pushGraphOverlay, readGraphSource } from "@/lib/client";
import type { GraphSnapshot } from "@/lib/workspace";

export function GraphSource({ scope, evidenceId }: { scope: GraphSnapshot["scope"]; evidenceId: string }) {
  const [source, setSource] = useState<Awaited<ReturnType<typeof readGraphSource>>>();
  const [replacement, setReplacement] = useState("");
  const [editing, setEditing] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState<Awaited<ReturnType<typeof previewGraphEdit>>>();
  const [overlay, setOverlay] = useState<Awaited<ReturnType<typeof pushGraphOverlay>>>();
  const [approved, setApproved] = useState(false);
  const [committed, setCommitted] = useState<Awaited<ReturnType<typeof commitGraphEdit>>>();
  const operation = useRef<AbortController>(null);
  useEffect(() => () => operation.current?.abort(), []);

  async function run<T>(work: (signal: AbortSignal) => Promise<T>, accept: (value: T) => void) {
    operation.current?.abort();
    const active = new AbortController();
    operation.current = active;
    setError("");
    setPending(true);
    try {
      const result = await work(active.signal);
      if (!active.signal.aborted) accept(result);
    } catch (reason) {
      if (!active.signal.aborted) setError(reason instanceof Error ? reason.message : "Source request failed.");
    } finally {
      if (!active.signal.aborted) setPending(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!source || pending) return;
    setPreview(undefined);
    setApproved(false);
    setCommitted(undefined);
    void run(signal => previewGraphEdit(scope, evidenceId, source.evidence.content_hash, replacement, signal), setPreview);
  }

  function updateOverlay() {
    if (!source || pending) return;
    void run(signal => pushGraphOverlay(scope, evidenceId, source.evidence.content_hash, replacement, signal, overlay), setOverlay);
  }

  function approveBranch() {
    if (!source || !preview?.syntax.valid || !approved || pending) return;
    void run(signal => commitGraphEdit(scope, evidenceId, source.evidence.content_hash, replacement, preview.preview_hash, signal), setCommitted);
  }

  return <div className="kg-source-preview">
    {!source && <button type="button" className="kg-button" disabled={pending} onClick={() => void run(
      signal => readGraphSource(scope, evidenceId, signal), setSource,
    )}>{pending ? "Loading source…" : "Show source"}</button>}
    {source && <>
      <pre tabIndex={0} aria-label="Source excerpt">{source.text}</pre>
      {source.editable && !editing && <button type="button" className="kg-button" onClick={() => {
        setReplacement(source.text);
        setEditing(true);
      }}>Draft replacement</button>}
      {editing && <form className="kg-preview-form" onSubmit={submit}>
        <label>Replacement<textarea value={replacement} onChange={event => {
          setReplacement(event.target.value); setPreview(undefined); setApproved(false); setCommitted(undefined);
        }} maxLength={8000} rows={5} disabled={pending} /></label>
        <div className="kg-evidence-actions">
          <button type="submit" className="kg-button" disabled={pending}>{pending ? "Working…" : "Preview edit"}</button>
          <button type="button" className="kg-button" disabled={pending} onClick={updateOverlay}>{overlay ? "Update shadow graph" : "Start shadow graph"}</button>
        </div>
      </form>}
    </>}
    {error && <p role="alert" className="kg-source-error">{error}</p>}
    {preview && <div className="kg-preview-result">
      <p role="status" data-valid={preview.syntax.valid}>{preview.syntax.valid ? "Syntax passed" : "Syntax failed"} · {preview.syntax.language}</p>
      {preview.syntax.message && <p>{preview.syntax.message}</p>}
      <pre tabIndex={0} aria-label="Proposed diff">{preview.patch || "No changes"}</pre>
      {preview.syntax.valid && preview.patch && !committed && <div className="kg-approval">
        <label><input type="checkbox" checked={approved} onChange={event => setApproved(event.target.checked)} disabled={pending} />
          I approve this diff for a new local branch.</label>
        <button type="button" className="kg-button" disabled={!approved || pending} onClick={approveBranch}>Commit to new branch</button>
      </div>}
      {committed && <p className="kg-commit-result" role="status">
        Edit branch ready <code>{committed.branch_ref.replace("refs/heads/", "")}</code> at <code>{committed.commit_sha.slice(0, 12)}</code>.
        Refresh branches to open it.
      </p>}
    </div>}
    {overlay && <details className="kg-overlay" open>
      <summary>Shadow graph · generation {overlay.generation}</summary>
      <p>{overlay.syntax.valid ? `${overlay.records.length} observations${overlay.truncated ? " · partial" : ""}` : "Syntax failed"}</p>
      <ul>{overlay.records.slice(0, 10).map((record, index) => <li key={index}>{record.kind} · {record.name}</li>)}</ul>
      <button type="button" className="kg-button" disabled={pending} onClick={() => setOverlay(undefined)}>Close shadow graph</button>
    </details>}
  </div>;
}
