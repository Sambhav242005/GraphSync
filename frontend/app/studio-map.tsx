"use client";

import { useMemo, useState } from "react";
import { request } from "@/lib/client";
import type { Snapshot } from "@/lib/workspace";
import {
  api, query, useResource, type ItemHistory, type KnowledgeMap, type MapItem, type Timeline,
} from "./studio-data";

const tabs = ["features", "code", "relationships"] as const;
type Tab = (typeof tabs)[number];

const tabLabels: Record<Tab, string> = {
  features: "Features",
  code: "Code",
  relationships: "Relationships",
};

type Focus = { commit: string; overlay?: string; generation?: number };

function short(value: string, length = 8) {
  return value.slice(0, length);
}

function line(item: MapItem) {
  return `${item.path}:${item.start_line}`;
}

export function SemanticMap({ snapshot, timeline }: { snapshot: Snapshot; timeline: Timeline }) {
  const [chosen, setChosen] = useState("head");
  const [tab, setTab] = useState<Tab>("features");
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("all");
  const [selectedId, setSelectedId] = useState<string>();
  const [revision, setRevision] = useState(0);
  const [building, setBuilding] = useState("");
  const [notice, setNotice] = useState("");

  const worktree = chosen === "worktree" ? timeline.overlay : undefined;
  const commit = worktree?.base_sha ?? (chosen === "head" ? timeline.head : chosen);
  const focus: Focus = { commit, overlay: worktree?.content_hash, generation: worktree?.generation };
  const url = query(api(snapshot, "knowledge/map"), {
    ref: snapshot.ref, commit: focus.commit, overlay: focus.overlay, generation: focus.generation,
  });
  const resource = useResource<KnowledgeMap>(url, 0, revision);
  const map = resource?.data;

  const grouped = useMemo(() => {
    const needle = search.trim().toLowerCase();
    const rows = (map?.items ?? []).filter((item) => {
      if (status !== "all" && item.status !== status) return false;
      if (!needle) return true;
      return `${item.name} ${item.description} ${item.path} ${item.relation ?? ""}`
        .toLowerCase().includes(needle);
    });
    return {
      features: rows.filter((item) => item.kind === "feature"),
      code: rows.filter((item) => item.kind === "code"),
      relationships: rows.filter((item) => item.kind === "edge"),
    };
  }, [map, search, status]);

  const byId = useMemo(() => new Map((map?.items ?? []).map((item) => [item.id, item])), [map]);
  const selected = selectedId ? byId.get(selectedId) : undefined;
  const visible = grouped[tab];

  async function build(refresh: boolean) {
    if (building) return;
    setBuilding(refresh ? "Refreshing the semantic map…" : "Extracting the semantic map…");
    setNotice("");
    try {
      await request<KnowledgeMap>(api(snapshot, "knowledge/map/refresh"), undefined, {
        ref: snapshot.ref, commit: focus.commit, overlay: focus.overlay,
      });
      setRevision((value) => value + 1);
    } catch (error) {
      setNotice((error as Error).message);
    } finally {
      setBuilding("");
    }
  }

  function pick(item: MapItem) {
    setSelectedId(item.id);
  }

  return <div className="studio-split">
    <section className="studio map-panel" aria-label="Knowledge map">
      <div className="studio-bar">
        <div>
          <h2>Knowledge map</h2>
          <p className="studio-caption">Structural evidence from Git, Python AST and Tree-sitter, with local-model descriptions layered on top.</p>
        </div>
        <button type="button" className="studio-action" disabled={Boolean(building) || map?.state === "pending"}
          onClick={() => void build(true)}>{map?.state === "pending" ? "Build map" : "Refresh map"}</button>
      </div>

      <div className="map-controls">
        <label>Revision
          <select value={chosen} onChange={(event) => { setChosen(event.target.value); setSelectedId(undefined); }}>
            <option value="head">Branch head · {short(timeline.head, 7)}</option>
            {timeline.overlay && <option value="worktree">Working tree · {timeline.overlay.paths.length} paths</option>}
            {timeline.commits.filter((entry) => entry.sha !== timeline.head).map((entry) => (
              <option key={entry.sha} value={entry.sha}>{short(entry.sha, 7)} · {entry.subject || "Untitled commit"}</option>
            ))}
          </select>
        </label>
        <label>Status
          <select value={status} onChange={(event) => setStatus(event.target.value)}>
            <option value="all">All evidence</option>
            <option value="observed">Observed</option>
            <option value="inferred">Inferred</option>
            <option value="reviewed">Reviewed</option>
            <option value="disputed">Disputed</option>
          </select>
        </label>
        <label className="map-search">Search
          <input type="search" value={search} placeholder="Feature, path or relation" maxLength={120}
            onChange={(event) => setSearch(event.target.value)} />
        </label>
      </div>

      {resource?.error && <p className="studio-notice" role="alert">{resource.error}</p>}
      {notice && <p className="studio-notice" role="alert">{notice}</p>}
      {building && <p className="studio-notice" role="status">{building}</p>}
      {!resource && !building && <p className="studio-notice" role="status">Reading the semantic map…</p>}

      {map && <>
        <div className="map-summary" role="status">
          <span className="map-state" data-state={map.state}>{map.state}</span>
          <span>{grouped.features.length} features</span>
          <span>{grouped.code.length} code records</span>
          <span>{grouped.relationships.length} relationships</span>
          <span className="studio-caption">Extractor {map.extractor_version}</span>
        </div>
        {map.error && <p className="studio-notice" role="status">{map.error}</p>}
        {map.truncated && <p className="studio-caption">The map is a bounded window over this revision.</p>}
        {map.state === "pending" && <div className="map-empty">
          <h3>No semantic projection yet</h3>
          <p>Build the map to extract feature descriptions and relationships for <code>{short(focus.commit, 12)}</code>.
            The first build sends bounded, redacted source packets to the local Ollama extractor.</p>
          <button type="button" className="studio-action primary" disabled={Boolean(building)}
            onClick={() => void build(false)}>Build semantic map</button>
        </div>}

        {map.state !== "pending" && <>
          <div className="map-tabs" role="tablist" aria-label="Knowledge map sections">
            {tabs.map((value) => <button key={value} type="button" role="tab" aria-selected={tab === value}
              className="map-tab" onClick={() => setTab(value)}>
              {tabLabels[value]}<span>{grouped[value].length}</span>
            </button>)}
          </div>
          {visible.length === 0 ? <div className="map-empty"><h3>No matching evidence</h3>
            <p>Adjust the search or status filter, or refresh the map.</p></div> :
            <ul className="map-list" aria-label={tabLabels[tab]}>
              {visible.map((item) => <li key={item.id}>
                <button type="button" className="map-row" aria-pressed={selected?.id === item.id}
                  onClick={() => pick(item)}>
                  <span className="map-row-main">
                    <strong>{item.name}</strong>
                    <small>{item.description}</small>
                  </span>
                  <span className="map-row-meta">
                    <code>{line(item)}</code>
                    <span className="map-status" data-status={item.status}>{item.status}</span>
                    {item.model && <span className="map-model" title={item.model}>{item.model.split("@")[0]}</span>}
                  </span>
                </button>
              </li>)}
            </ul>}
        </>}
      </>}
    </section>

    <div className="studio-inspector">
      {selected ? <MapInspector key={selected.id + selected.version} snapshot={snapshot} focus={focus}
        item={selected} byId={byId} onReviewed={() => setRevision((value) => value + 1)} /> :
        <section className="studio map-inspector"><header className="studio-bar"><h2>Evidence inspector</h2></header>
          <p className="studio-caption">Select a feature, code record or relationship to inspect its source, model attribution and review history.</p>
        </section>}
    </div>
  </div>;
}

function MapInspector({ snapshot, focus, item, byId, onReviewed }: {
  snapshot: Snapshot; focus: Focus; item: MapItem; byId: Map<MapItem["id"], MapItem>; onReviewed: () => void;
}) {
  const [description, setDescription] = useState(item.description);
  const [pending, setPending] = useState("");
  const [notice, setNotice] = useState("");
  const history = useResource<ItemHistory>(query(api(snapshot, "knowledge/map/history"), {
    ref: snapshot.ref, item: item.id,
  }));

  async function review(next: "reviewed" | "disputed") {
    if (pending) return;
    setPending(next);
    setNotice("");
    try {
      await request<MapItem>(api(snapshot, "knowledge/map/review"), undefined, {
        ref: snapshot.ref, commit: focus.commit, overlay: focus.overlay, id: item.id,
        expected_version: item.version, status: next,
        description: description.trim() && description.trim() !== item.description ? description.trim() : undefined,
      });
      onReviewed();
    } catch (error) {
      setNotice((error as Error).message);
    } finally {
      setPending("");
    }
  }

  const links = [...byId.values()].filter((entry) => entry.kind === "edge" &&
    (entry.source === item.id || entry.target === item.id));

  return <section className="studio map-inspector" aria-label="Selected map evidence">
    <header className="studio-bar"><h2>{item.name}</h2><span className="map-status" data-status={item.status}>{item.status}</span></header>
    <dl className="detail-meta">
      <div><dt>Kind</dt><dd>{item.kind}</dd></div>
      <div><dt>Revision</dt><dd><code>{short(focus.commit, 10)}</code>{focus.overlay ? " · worktree" : ""}</dd></div>
      <div><dt>Evidence</dt><dd><code>{line(item)}</code></dd></div>
      <div><dt>Version</dt><dd>{item.version}</dd></div>
      <div><dt>Model attribution</dt><dd>{item.model || "No recorded model operation"}</dd></div>
    </dl>

    <label>Description
      <textarea value={description} rows={4} maxLength={600} onChange={(event) => setDescription(event.target.value)} />
    </label>
    <div className="studio-actions">
      <button type="button" className="studio-action primary" disabled={Boolean(pending)}
        onClick={() => void review("reviewed")}>{pending === "reviewed" ? "Saving…" : "Mark reviewed"}</button>
      <button type="button" className="studio-action" disabled={Boolean(pending)}
        onClick={() => void review("disputed")}>{pending === "disputed" ? "Saving…" : "Dispute"}</button>
    </div>
    {notice && <p className="studio-notice" role="alert">{notice}</p>}

    <details open><summary>Source excerpt</summary><pre className="evidence-excerpt" tabIndex={0}>{item.excerpt || "No excerpt was captured."}</pre></details>

    {item.kind === "edge" && <section className="map-links">
      <h3>Relationship</h3>
      <p><code>{byId.get(item.source ?? "")?.name ?? item.source ?? "?"}</code>
        <span className="map-relation"> {item.relation ?? "relates to"} </span>
        <code>{byId.get(item.target ?? "")?.name ?? item.target ?? "?"}</code></p>
    </section>}

    {links.length > 0 && <section className="map-links"><h3>Connections</h3>
      <ul>{links.slice(0, 8).map((edge) => <li key={edge.id}>
        <span>{byId.get(edge.source ?? "")?.name ?? edge.source}</span>
        <span className="map-relation">{edge.relation ?? "relates to"}</span>
        <span>{byId.get(edge.target ?? "")?.name ?? edge.target}</span>
      </li>)}</ul>
    </section>}

    <details><summary>Review history ({history?.data?.entries.length ?? 0})</summary>
      {history?.error && <p role="alert">{history.error}</p>}
      <ol className="map-history">{(history?.data?.entries ?? []).map((entry, index) => <li key={`${entry.commit}-${index}`}>
        <code>{short(entry.commit, 8)}</code>
        <span className="map-status" data-status={entry.item.status}>{entry.item.status}</span>
        <span>v{entry.item.version}</span>
        <small>{entry.item.description}</small>
      </li>)}</ol>
    </details>
  </section>;
}
