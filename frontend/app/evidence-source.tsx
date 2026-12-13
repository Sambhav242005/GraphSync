"use client";

import { useEffect, useState } from "react";
import { evidenceRequest } from "@/lib/client";
import type { components } from "@/lib/api.generated";
import type { Snapshot } from "@/lib/workspace";

export function EvidenceSource({ snapshot, evidence, asOf }: {
  snapshot: Snapshot; evidence: string; asOf?: string;
}) {
  const [view, setView] = useState<components["schemas"]["GraphSourceView"]>();
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    setView(undefined);
    setError("");
    evidenceRequest(snapshot, "citation", { evidence_id: evidence, as_of: asOf }, controller.signal)
      .then(result => { if (!controller.signal.aborted) setView(result); })
      .catch(reason => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [snapshot, evidence, asOf]);
  if (error) return <p role="alert">{error}</p>;
  if (!view || view.evidence.id !== evidence) return <p role="status">Reading the committed source…</p>;
  return <section className="source-block" aria-label="Source citation">
    <div><code>{view.path} · lines {view.range.start_line}–{view.range.end_line}</code>
      <small title={view.scope.commit_sha}>Read only · {view.scope.commit_sha.slice(0, 10)}</small></div>
    <pre tabIndex={0} className="evidence-source">{view.text.split("\n").map((text, index) =>
      <span key={index}><i aria-hidden="true">{index + view.range.start_line}</i>{text}{"\n"}</span>)}</pre>
    <small>Evidence {evidence.slice(0,12)} · SHA-256 {view.evidence.content_hash.slice(0,16)}</small>
  </section>;
}
