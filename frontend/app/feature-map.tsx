"use client";

import { useMemo, useState } from "react";
import { request } from "@/lib/client";
import type { Snapshot } from "@/lib/workspace";
import { api, query, useResource, type KnowledgeMap, type MapItem } from "./studio-data";
import "./feature-map.css";

function Evidence({ item }: { item: MapItem }) {
  return <details className="fm-source" open>
    <summary><strong>{item.name}</strong><code>{item.path}:{item.start_line}{item.end_line !== item.start_line && `–${item.end_line}`}</code></summary>
    {item.excerpt ? <pre tabIndex={0} aria-label="Source excerpt">{item.excerpt}</pre> : <p>No excerpt recorded.</p>}
  </details>;
}

export function FeatureMap({ snapshot }: { snapshot: Snapshot }) {
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [selection, setSelection] = useState("");
  const scope = { ref: snapshot.ref, commit: snapshot.commit_sha };
  const resource = useResource<KnowledgeMap>(query(api(snapshot, "knowledge/map"), scope), 0, revision);
  const map = resource?.data;
  const { features, implementations } = useMemo(() => {
    const items = map?.items ?? [];
    const code = new Map(items.filter(item => item.kind === "code").map(item => [item.id, item]));
    const implementations = new Map<string, MapItem[]>();
    for (const edge of items) {
      if (edge.kind !== "edge" || edge.relation !== "implemented_by" || !edge.source || !edge.target) continue;
      const symbol = code.get(edge.target);
      if (symbol) {
        const list = implementations.get(edge.source) ?? [];
        list.push(symbol);
        implementations.set(edge.source, list);
      }
    }
    return { features: items.filter(item => item.kind === "feature" && item.model), implementations };
  }, [map]);
  const active = features.find(item => item.id === selection) ?? features[0];
  const sources = active ? implementations.get(active.id) ?? [] : [];
  const pending = map?.state === "pending";

  async function generate() {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await request<KnowledgeMap>(api(snapshot, "knowledge/map/refresh"), undefined, scope);
      setRevision(value => value + 1);
    } catch (problem) {
      setError((problem as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <section className="fm-panel" aria-label="Feature map">
    <header className="fm-head">
      <div><h2>Features and implementation</h2><p>Committed source · <code>{scope.commit.slice(0, 12)}</code></p></div>
      {resource?.error ? <button className="studio-action" onClick={() => setRevision(value => value + 1)}>Retry loading</button> :
        <button className="studio-action primary" disabled={!map || busy} onClick={() => void generate()}>
          {busy ? "Generating…" : pending ? "Generate feature map" : "Refresh feature map"}
        </button>}
    </header>
    {resource?.error && <p className="studio-notice" role="alert">{resource.error}</p>}
    {error && <p className="studio-notice" role="alert">{error}</p>}
    {busy && <p className="studio-notice" role="status">Extracting features from redacted code excerpts with the local Ollama model…</p>}
    {!resource && <p role="status">Loading this revision’s feature map…</p>}
    {map?.error && <p className="studio-notice" role="status">{map.error}</p>}
    {map?.truncated && <p className="studio-caption">Partial coverage · Only part of this revision was indexed.</p>}
    {map && !active && <div className="map-empty">
      <h3>{pending ? "Generate features for this revision" : "No model-backed features for this revision"}</h3>
      <p>{pending ? "The small local extraction model proposes features from bounded source excerpts. Each proposal keeps its model attribution and supporting code."
        : "Only proposals anchored to source evidence appear here."}</p>
    </div>}
    {active && <div className="fm-layout">
      <div className="fm-index">
        <h3>Features <span>{features.length}</span></h3>
        <ul aria-label="Extracted features">{features.map(item => <li key={item.id}>
          <button type="button" aria-pressed={active.id === item.id} onClick={() => setSelection(item.id)}>
            <strong>{item.name}</strong><code>{item.path}</code>
          </button>
        </li>)}</ul>
      </div>
      <article className="fm-detail" aria-label="Feature implementation">
        <div className="fm-byline"><span className="map-status" data-status={active.status}>{active.status}</span>
          <code title={active.model ?? undefined}>{active.model?.split("@")[0]}</code></div>
        <h3>{active.name}</h3><p>{active.description}</p>
        <div className="fm-implementations"><h4>{sources.length ? "Implemented by" : "Recorded evidence"}</h4>
          {(sources.length ? sources : [active]).map(item => <Evidence key={active.id + item.id} item={item} />)}
        </div>
      </article>
    </div>}
  </section>;
}
