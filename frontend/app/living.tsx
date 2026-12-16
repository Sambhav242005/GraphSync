"use client";

import { useMemo, useState } from "react";
import { indexGraph, request } from "@/lib/client";
import { projectIdPattern, shortRef, type Snapshot } from "@/lib/workspace";
import { api, query, useResource } from "./studio-data";
import "./living.css";

type Level = "system" | "feature" | "code";
type ScopeOption = Pick<Snapshot, "id" | "ref" | "commit_sha">;

type Evidence = {
  id: string;
  label: string;
  path: string | null;
  lines: string | null;
  source_hash: string | null;
  status: string;
  predicate: string | null;
};

type Unit = {
  id: string;
  level: Level;
  title: string;
  summary: string;
  flow: string[];
  status: string;
  stale: boolean;
  disputed: boolean;
  ref: string;
  commit_sha: string;
  evidence: Evidence[];
  dependencies: string[];
};

type Architecture = {
  ref: string;
  commit_sha: string;
  overlay_hash: string | null;
  generation: number;
  state: string;
  system: Unit | null;
  features: Unit[];
  code: Unit[];
  unresolved: string[];
  coverage: string;
  generated_at: string;
};

type Delta = {
  from_version: number;
  to_version: number;
  added: string[];
  changed: string[];
  removed: string[];
  state: string;
};

type ContextState = {
  subscription: {
    session_id: string;
    ref: string;
    delivered_version: number;
    acked_version: number;
    latest_version: number;
    state: "pending" | "delivered" | "acked";
  };
  manifest: { version: number; records: { id: string; title: string }[] } | null;
  delta: Delta | null;
  pending: boolean;
  delivered: boolean;
  acked: boolean;
  note: string;
};

type Comparison = {
  source_ref: string;
  target_ref: string;
  added: string[];
  changed: string[];
  removed: string[];
  proposal_only: string[];
  compared: boolean;
  note: string;
};

type Answer = {
  answer: string;
  unresolved: boolean;
  abstention_reason: string | null;
  sources: string[];
  coverage: string;
};

const levels: { id: Level; label: string }[] = [
  { id: "system", label: "System" },
  { id: "feature", label: "Feature" },
  { id: "code", label: "Code" },
];

function scopeOf(snapshot: ScopeOption) {
  return { snapshot: snapshot.id, ref: snapshot.ref, commit: snapshot.commit_sha };
}

function short(value: string, length = 8) {
  return value.slice(0, length);
}

export function Living({ snapshot, snapshots = [], session = "operator" }: {
  snapshot: Snapshot;
  snapshots?: ScopeOption[];
  session?: string;
}) {
  const options = snapshots.length ? snapshots : [snapshot];
  const [chosenId, setChosenId] = useState(snapshot.id);
  const selected = options.find((option) => option.id === chosenId) ?? snapshot;
  const fullSnapshot: Snapshot = { ...snapshot, ...selected };
  const [level, setLevel] = useState<Level>("system");
  const [selectedUnit, setSelectedUnit] = useState<string>();
  const [selectedEvidence, setSelectedEvidence] = useState<string>();
  const [showEvidence, setShowEvidence] = useState(true);
  const [queryText, setQueryText] = useState("");
  const [compareOpen, setCompareOpen] = useState(false);
  const [compareRef, setCompareRef] = useState("refs/heads/feature");
  const [compareCommit, setCompareCommit] = useState("");
  const [comparison, setComparison] = useState<Comparison>();
  const [compareError, setCompareError] = useState("");
  const [historyOpen, setHistoryOpen] = useState(false);
  const [contextRevision, setContextRevision] = useState(0);
  const [contextAction, setContextAction] = useState("");
  const [contextError, setContextError] = useState("");
  const [answer, setAnswer] = useState<Answer>();
  const [answerError, setAnswerError] = useState("");

  const [publishing, setPublishing] = useState(false);
  const [publicationError, setPublicationError] = useState("");
  const [publicationRevision, setPublicationRevision] = useState(0);
  const architectureUrl = query(api(fullSnapshot, "living/architecture"), scopeOf(selected));
  const architectureResource = useResource<Architecture>(architectureUrl, 0, publicationRevision);
  const architecture = architectureResource?.data;
  const architectureState = architecture?.state === "ready" && fullSnapshot.state === "partial"
    ? "partial" : architecture?.state ?? resourceState(architectureResource);
  const contextUrl = query(api(snapshot, "context/state"), { session, ref: selected.ref });
  const contextResource = useResource<ContextState>(contextUrl, 0, contextRevision);
  const context = contextResource?.data;
  const unitIds = useMemo(() => {
    if (!architecture) return "";
    return [architecture.system?.id, ...architecture.features.map((unit) => unit.id),
      ...architecture.code.map((unit) => unit.id)].filter(Boolean).slice(0, 12).join(",");
  }, [architecture]);
  const historyUrl = historyOpen && unitIds
    ? query(api(fullSnapshot, "living/history"), { ref: selected.ref, units: unitIds }) : undefined;
  const historyResource = useResource<{ entries: { commit: string; title: string; status: string; version: number }[] }>(historyUrl);

  const units = architecture
    ? [...(architecture.system ? [architecture.system] : []), ...architecture.features, ...architecture.code]
    : [];
  const visible = units.filter((unit) => unit.level === level).filter((unit) => {
    const needle = queryText.trim().toLowerCase();
    return !needle || `${unit.title} ${unit.summary}`.toLowerCase().includes(needle);
  });
  const chosen = units.find((unit) => unit.id === selectedUnit) ?? visible[0];
  const evidence = chosen?.evidence.find((item) => item.id === selectedEvidence);

  function switchSnapshot(id: string) {
    const next = options.find((option) => option.id === id);
    setChosenId(id);
    setPublicationError("");
    setCompareRef(next?.ref === snapshot.ref ? "refs/heads/feature" : snapshot.ref);
    setCompareCommit("");
    setSelectedUnit(undefined);
    setSelectedEvidence(undefined);
    setComparison(undefined);
    setAnswer(undefined);
    setCompareError("");
    setAnswerError("");
  }

  async function publishIndex() {
    setPublishing(true);
    setPublicationError("");
    try {
      const graph = await indexGraph(fullSnapshot);
      if (!graph.nodes.length) setPublicationError("No supported source was found at this revision.");
      setPublicationRevision(value => value + 1);
    } catch (error) {
      setPublicationError((error as Error).message);
    } finally {
      setPublishing(false);
    }
  }

  async function runCompare() {
    if (!compareCommit.trim() || !projectIdPattern.test(snapshot.project_id)) return;
    setCompareError("");
    setComparison(undefined);
    try {
      const result = await request<Comparison>(api(fullSnapshot, "living/compare"), undefined, {
        ref: selected.ref, commit: selected.commit_sha,
        compare_ref: compareRef, compare_commit: compareCommit.trim(),
      });
      setComparison(result);
    } catch (error) {
      setCompareError((error as Error).message);
    }
  }

  async function runContext(action: "deliver" | "ack", version?: number) {
    setContextError("");
    setContextAction(action);
    try {
      if (action === "deliver") {
        await request<ContextState>(api(snapshot, "context/deliver"), undefined,
          { session, ref: selected.ref });
      } else {
        await request<ContextState>(api(snapshot, "context/ack"), undefined,
          { session, ref: selected.ref, version });
      }
      setContextRevision((value) => value + 1);
    } catch (error) {
      setContextError((error as Error).message);
    } finally {
      setContextAction("");
    }
  }

  async function askAbout(unit: Unit) {
    setAnswer(undefined);
    setAnswerError("");
    try {
      const result = await request<Answer>(api(fullSnapshot, "living/retrieve"), undefined, {
        question: `What evidence supports ${unit.title}?`,
        ref: unit.ref, commit: unit.commit_sha,
      });
      setAnswer(result);
    } catch (error) {
      setAnswerError((error as Error).message);
    }
  }

  return <section className="lv-view" aria-label="Living architecture">
    <header className="lv-header">
      <div>
        <h2>Living architecture</h2>
        <p className="lv-caption">A readable view of one exact revision. Every statement links to source evidence.</p>
      </div>
      <div className="lv-controls">
        {snapshots.length > 0 && <label>Branch snapshot
          <select disabled={publishing} aria-label="Branch snapshot" value={chosenId}
            onChange={(event) => switchSnapshot(event.target.value)}>
            {options.map((option) => <option key={option.id} value={option.id}>
              {shortRef(option.ref)} · {short(option.commit_sha, 7)}
            </option>)}
          </select>
        </label>}
        <button type="button" className="lv-button" aria-pressed={historyOpen}
          onClick={() => setHistoryOpen((value) => !value)}>History</button>
        <button type="button" className="lv-button" aria-pressed={compareOpen}
          onClick={() => setCompareOpen((value) => !value)}>Compare branch</button>
      </div>
    </header>

    <div className="lv-scope" role="status">
      <code>{shortRef(selected.ref)}</code>
      <code title={selected.commit_sha}>{short(selected.commit_sha, 12)}</code>
      <span data-state={architectureState}>{architectureState}</span>
      {architecture?.generation ? <span>Overlay generation {architecture.generation}</span> : null}
    </div>

    {architectureResource?.error && <p className="lv-error" role="alert">{architectureResource.error}</p>}
    {!architectureResource && <p className="lv-empty" role="status">Reading this revision’s architecture…</p>}
    {architecture && !units.length && <div className="lv-empty" role="status">
      <h3>Nothing published at this revision</h3>
      <p>{architecture.coverage}</p>
      {!fullSnapshot.overlay_hash && fullSnapshot.state !== "unavailable" &&
        <button className="lv-button" type="button" disabled={publishing} onClick={publishIndex}>
          {publishing ? "Reading committed source…" : "Build from committed source"}
        </button>}
      {publicationError && <p role="alert" className="lv-error">{publicationError}</p>}
    </div>}

    {architecture && units.length > 0 && <>
      <div className="lv-levels" role="tablist" aria-label="Architecture levels">
        {levels.map((item) => <button key={item.id} type="button" role="tab"
          aria-selected={level === item.id} aria-controls="lv-panel"
          onClick={() => { setLevel(item.id); setSelectedUnit(undefined); setSelectedEvidence(undefined); }}>
          {item.label}<span>{item.id === "system" ? (architecture.system ? 1 : 0) :
            item.id === "feature" ? architecture.features.length : architecture.code.length}</span>
        </button>)}
        <label className="lv-search">Find a unit<input type="search" aria-label="Find a unit"
          value={queryText} placeholder="Name or summary" onChange={(event) => setQueryText(event.target.value)} /></label>
        <label className="lv-check"><input type="checkbox" checked={showEvidence}
          onChange={(event) => setShowEvidence(event.target.checked)} />Show evidence</label>
      </div>

      <div className="lv-layout" id="lv-panel" role="tabpanel">
        <section className="lv-canvas" aria-label={`${level} architecture`}>
          <p className="lv-summary" role="status">{architecture.coverage}</p>
          {level === "system" && architecture.system && <div className="lv-system-story">
            <article className="lv-story-card"><h3>{architecture.system.title}</h3>
              <p>{architecture.system.summary}</p></article>
            <ol className="lv-story-flow" aria-label="System flow">
              {architecture.system.flow.length ? architecture.system.flow.map((step, index) =>
                <li key={`${step}-${index}`}>{step}</li>) :
                <li>No feature flow was published at this revision.</li>}
            </ol>
          </div>}
          {visible.length === 0 ? <div className="lv-empty"><h3>No matching units</h3>
            <p>Adjust the search or choose another level.</p></div> :
            <ul className="lv-units" aria-label={`${level} units`}>
              {visible.map((unit) => <li key={unit.id}>
                <button type="button" className="lv-unit" aria-pressed={chosen?.id === unit.id}
                  onClick={() => { setSelectedUnit(unit.id); setSelectedEvidence(undefined); }}>
                  <strong>{unit.title}</strong>
                  <span>{unit.summary}</span>
                  <span className="lv-tags">
                    <span data-status={unit.status}>{unit.status}</span>
                    {unit.stale && <span data-status="stale">Stale</span>}
                    {unit.disputed && <span data-status="disputed">Disputed</span>}
                    {unit.dependencies.length > 0 && <span>{unit.dependencies.length} dependencies</span>}
                  </span>
                </button>
              </li>)}
            </ul>}
          {level === "feature" && chosen && chosen.flow.length > 0 && <ol className="lv-steps" aria-label="Feature steps">
            {chosen.flow.map((step, index) => <li key={`${step}-${index}`}>
              <span className="lv-step-index">{index + 1}</span>{step}</li>)}
          </ol>}
          {architecture.unresolved.length > 0 && <p className="lv-caption" role="status">
            Unresolved references: {architecture.unresolved.join(", ")}. They are not counted as verified behavior.
          </p>}
        </section>

        <aside className="lv-inspector" aria-label="Evidence inspector">
          <h3>{chosen ? chosen.title : "Evidence inspector"}</h3>
          {!chosen ? <p className="lv-caption">Select a unit to read its summary, flow and cited source spans.</p> : <>
            <p>{chosen.summary}</p>
            <dl className="lv-meta">
              <div><dt>Level</dt><dd>{chosen.level}</dd></div>
              <div><dt>Revision</dt><dd><code>{short(chosen.commit_sha, 10)}</code></dd></div>
              <div><dt>Status</dt><dd data-status={chosen.status}>{chosen.status}</dd></div>
              <div><dt>Version source</dt><dd>{chosen.ref}</dd></div>
            </dl>
            {showEvidence && <section className="lv-evidence" aria-label="Evidence drilldown">
              <h4>Source evidence</h4>
              {chosen.evidence.length === 0 ? <p className="lv-caption">No source span was cited for this unit.</p> :
                <ul>{chosen.evidence.map((item) => <li key={item.id}>
                  <button type="button" aria-pressed={selectedEvidence === item.id}
                    onClick={() => setSelectedEvidence(item.id)}>
                    <code>{item.path ?? item.label}</code>
                    <span>{item.lines ?? "No line span"}</span>
                  </button>
                </li>)}</ul>}
              {evidence && <div className="lv-evidence-detail" role="status">
                <p><code>{evidence.id}</code></p>
                <p>{evidence.path ?? "No path"} · {evidence.lines ?? "No line span"}</p>
                <p>Status: <span data-status={evidence.status}>{evidence.status}</span>
                  {evidence.predicate ? ` · ${evidence.predicate}` : ""}</p>
                {evidence.source_hash && <p><code>Hash {short(evidence.source_hash, 16)}</code></p>}
              </div>}
            </section>}
            <div className="lv-actions">
              <button type="button" className="lv-button" onClick={() => void askAbout(chosen)}>Ask about it</button>
            </div>
            {answer && <div className="lv-answer" role="status">
              <p>{answer.answer}</p>
              {answer.unresolved && <p className="lv-warning" data-status="stale">
                Abstained: {answer.abstention_reason ?? "Evidence was insufficient."}</p>}
              <ul>{answer.sources.map((source) => <li key={source}><code>{short(source, 16)}</code></li>)}</ul>
              <small>{answer.coverage}</small>
            </div>}
            {answerError && <p className="lv-error" role="alert">{answerError}</p>}
          </>}
        </aside>
      </div>
    </>}

    {historyOpen && <section className="lv-section" aria-label="Revision timeline">
      <h3>Revision timeline</h3>
      {!historyResource && <p role="status">Reading revision history…</p>}
      {historyResource?.error && <p role="alert">{historyResource.error}</p>}
      {historyResource?.data?.entries.length === 0 && <p className="lv-caption">No earlier revisions were published.</p>}
      <ol className="lv-timeline">{(historyResource?.data?.entries ?? []).map((entry, index) =>
        <li key={`${entry.commit}-${index}`}>
          <code>{short(entry.commit, 8)}</code><span>{entry.title}</span>
          <span data-status={entry.status}>{entry.status}</span><small>v{entry.version}</small>
        </li>)}</ol>
    </section>}

    {compareOpen && <section className="lv-section" aria-label="Branch comparison">
      <h3>Compare branch</h3>
      <p className="lv-caption">The target branch is shown as a proposal; its facts never become current on this branch.</p>
      <div className="lv-compare-form">
        <label>Target ref<input aria-label="Target ref" value={compareRef}
          onChange={(event) => setCompareRef(event.target.value)} maxLength={200} /></label>
        <label>Target commit<input aria-label="Target commit" value={compareCommit}
          placeholder="40-character commit SHA" onChange={(event) => setCompareCommit(event.target.value)} /></label>
        <button type="button" className="lv-button" onClick={() => void runCompare()}>Compare</button>
      </div>
      {compareError && <p className="lv-error" role="alert">{compareError}</p>}
      {comparison && <div className="lv-compare-result" role="status">
        <p><code>{shortRef(comparison.source_ref)}</code> → <code>{shortRef(comparison.target_ref)}</code></p>
        <p>{comparison.added.length} added · {comparison.changed.length} changed · {comparison.removed.length} removed</p>
        <p className="lv-caption">{comparison.note}</p>
        {(["added", "changed", "removed"] as const).map((key) => comparison[key].length > 0 &&
          <details key={key}><summary>{comparison[key].length} {key}</summary>
            <ul>{comparison[key].map((id) => <li key={id}><code>{short(id, 16)}</code></li>)}</ul>
          </details>)}
      </div>}
    </section>}

    <section className="lv-section lv-context" aria-label="Context manifest">
      <h3>Next-turn context</h3>
      {contextError && <p className="lv-error" role="alert">{contextError}</p>}
      {!contextResource && <p role="status">Reading context state…</p>}
      {contextResource?.code === "subscription_not_found"
        ? <p className="lv-caption">This session has no context subscription for this branch. You can still explore its source and evidence.</p>
        : contextResource?.error && <p role="alert">{contextResource.error}</p>}
      {context && <>
        <div className="lv-context-state" role="status">
          <span data-state={context.subscription.state}>{context.subscription.state}</span>
          <span>Delivered v{context.subscription.delivered_version}</span>
          <span>Acknowledged v{context.subscription.acked_version}</span>
          <span>Latest v{context.subscription.latest_version}</span>
        </div>
        <p className="lv-caption">{context.note}</p>
        {context.delta && <p>Delta {context.delta.from_version} → {context.delta.to_version}:
          {context.delta.added.length} added · {context.delta.changed.length} changed ·
          {context.delta.removed.length} removed · {context.delta.state}</p>}
        <div className="lv-actions">
          <button type="button" className="lv-button" disabled={!context.pending || Boolean(contextAction)}
            onClick={() => void runContext("deliver")}>
            {contextAction === "deliver" ? "Delivering…" : "Deliver next turn"}</button>
          <button type="button" className="lv-button" disabled={!context.delivered || Boolean(contextAction) ||
              context.subscription.latest_version === context.subscription.acked_version}
            onClick={() => void runContext("ack", context.subscription.latest_version)}>
            {contextAction === "ack" ? "Acknowledging…" : "Acknowledge"}</button>
        </div>
      </>}
    </section>
  </section>;
}

function resourceState(resource: { data?: unknown; error?: string } | undefined): string {
  if (!resource) return "pending";
  return resource.error ? "unavailable" : "ready";
}
