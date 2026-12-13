"use client";

import { useEffect, useState } from "react";
import type { components } from "@/lib/api.generated";
import { evidenceRequest, scopeInput } from "@/lib/client";
import { shortRef, type Snapshot } from "@/lib/workspace";
import { EvidenceSource } from "./evidence-source";

type Schema = components["schemas"];
type Architecture = Schema["Architecture"];
type Unit = Schema["Unit"];
type Level = "System" | "Feature" | "Code";

function exportArchitecture(data: Architecture) {
  const escape = (value: string) => value.replace(/[\r\n]/g, " ").replace(/[<>&\\#\[\]()*_!|~\x60]/g, c => "&#" + c.charCodeAt(0) + ";");
  const lines = ["# Living architecture", "", "Branch " + escape(data.scope.ref),
    "Commit " + data.scope.commit_sha, "Graph revision " + data.scope.graph_revision, "",
    "Inferred from committed source. Runtime behavior requires separate verification.",
    data.scope.state === "partial" ? "The index covers only part of the repository." : "", ""];
  for (const u of data.units) {
    lines.push("## " + escape(u.path), "", escape(u.summary), "");
    for (const [name, items] of [["Inputs", u.inputs], ["Steps", u.steps], ["Outputs", u.outputs],
        ["Failure paths", u.failure_paths], ["Local dependencies", u.dependencies], ["Unresolved", u.unresolved]] as const) {
      if (items.length) lines.push("### " + name, "", ...items.map(item => "- " + escape(item)), "");
    }
    lines.push("### Sources", "", "- " + escape(u.path) + " · " + u.evidence_ids[0],
      ...u.symbols.map(s => "- " + escape(s.name) + " at line " + s.line + " · " + s.evidence_id), "");
  }
  const href = URL.createObjectURL(new Blob([lines.join("\n")], {type:"text/markdown;charset=utf-8"}));
  const link = document.createElement("a");
  link.href = href;
  link.download = "graphsync-architecture-" + data.scope.commit_sha.slice(0, 10) + ".md";
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(href), 1000);
}

function Changes({ title, items }: {title: string; items: Schema["Change"][]}) {
  return items.length > 0 && <section className="difference">
    <h3>{title}</h3>
    {items.map(change => <div className="difference-row" key={change.topic}>
      <strong>{change.topic}</strong>
      <div><small>Selected</small>{change.here.join(", ") || "Absent"}</div>
      <div><small>Compared</small>{change.there.join(", ") || "Absent"}</div>
    </div>)}
  </section>;
}

function BranchDiff({ diff }: {diff: Schema["Comparison"]}) {
  return <section className="evidence-pane comparison">
    <h2>Compared with {shortRef(diff.scope.ref)} <code>{diff.scope.commit_sha.slice(0, 8)}</code></h2>
    <p>{diff.changed.length} modified · {diff.affected.length} affected by dependencies · {diff.unchanged} unchanged</p>
    {diff.scope.state === "partial" && <p className="warning">The compared index is partial.</p>}
    {[["Only on the selected revision", diff.only_here], ["Only on the compared revision", diff.only_there],
      ["Modified files", diff.changed], ["Affected files", diff.affected]].map(([name, paths]) =>
      Array.isArray(paths) && paths.length > 0 && <p key={String(name)}>{name} · <code>{paths.join(", ")}</code></p>)}
    <Changes title="Definitions and inputs" items={diff.contracts} />
    <Changes title="Revision requirements" items={diff.intent} />
  </section>;
}

function Notes({ title, items, empty }: {title: string; items: string[]; empty?: string}) {
  if (!items.length && !empty) return null;
  return <section className="unit-section">
    <h3>{title}</h3>
    {items.length ? <ul>{items.map((item, i) => <li key={i}>{item}</li>)}</ul> : <p>{empty}</p>}
  </section>;
}

function Feature({ unit, inspect, navigate }: {
  unit: Unit; inspect: (id: string) => void; navigate: (path: string) => void;
}) {
  return <>
    <div className="evidence-row"><h2>{unit.feature}</h2><span className="inference">Inferred from source</span></div>
    <p className="feature-description">{unit.summary}</p>
    {unit.steps.length > 0 && <section className="unit-section">
      <h3>Source flow</h3>
      <ol className="source-flow">{unit.steps.map((step, i) => <li key={i}>{step}</li>)}</ol>
    </section>}
    <div className="input-output">
      <Notes title="Inputs" items={unit.inputs} empty="No named inputs detected." />
      <Notes title="Outputs" items={unit.outputs} empty="No explicit return found." />
    </div>
    <Notes title="Failure paths" items={unit.failure_paths} empty="No explicit exception path found." />
    {unit.dependencies.length > 0 && <section className="unit-section">
      <h3>Local dependencies</h3>
      {unit.dependencies.map(path => <button className="link-action" key={path} onClick={() => navigate(path)}>{path}</button>)}
    </section>}
    <section className="unit-section">
      <h3>Code evidence</h3>
      {unit.symbols.map(symbol => <button type="button" className="symbol-row" key={symbol.node_id}
        aria-label={"Inspect " + symbol.name} onClick={() => inspect(symbol.node_id)}>
        <code>{symbol.name}</code><small>{symbol.kind} · line {symbol.line}</small>
      </button>)}
      {!unit.symbols.length && <p>No addressable symbols found in this file.</p>}
    </section>
    <Notes title="Unresolved references" items={unit.unresolved} />
    <small className="unit-tail">{unit.model_version} · {unit.reused_from ? "Reused after dependency checks" : "Generated for this revision"}</small>
  </>;
}

function SystemView({system, units, navigate}: {system: Schema["System"]; units: Unit[]; navigate: (path: string) => void}) {
  return <>
    <h2>{system.directory === "." ? "Root files" : system.directory}</h2>
    <p>{units.length} indexed {units.length === 1 ? "file" : "files"} · {system.dependencies.length} imports outside this directory</p>
    <section className="unit-section">
      <h3>Files and local imports</h3>
      <p>Choose a file to inspect its feature. Connections show inferred import targets.</p>
      <div className="system-flows">
        {units.map(u => <div className="system-flow" key={u.path}>
          <button onClick={() => navigate(u.path)}><strong>{u.feature}</strong><code>{u.path}</code></button>
          {u.dependencies.length > 0 ? <>
            <svg viewBox="0 0 40 20" width="40" height="20" aria-label="Imports">
              <path d="M1 10h35m-7 -6 7 6-7 6" fill="none" stroke="currentColor" strokeWidth="1.5" />
            </svg>
            <div>{u.dependencies.map(path => <button key={path} onClick={() => navigate(path)}>{path}</button>)}</div>
          </> : <small>No resolved local imports</small>}
        </div>)}
      </div>
    </section>
    <Notes title="Entry points" items={system.entry_points}/>
  </>;
}

function Explorer({ data, snapshot }: {data: Architecture; snapshot: Snapshot}) {
  const [level, setLevel] = useState<Level>("Feature");
  const [filter, setFilter] = useState("");
  const [file, setFile] = useState("");
  const [symbol, setSymbol] = useState("");
  const query = filter.toLocaleLowerCase().trim();
  const matching = data.units.filter(u => [u.path, u.feature, ...u.symbols.map(s => s.name)]
    .some(s => s.toLocaleLowerCase().includes(query)));
  const unit = matching.find(u => u.path === file) || matching[0];
  const current = unit?.symbols.find(s => s.node_id === symbol) || unit?.symbols[0];
  const system = data.systems.find(s => s.paths.includes(unit?.path));
  const navigate = (path: string) => { setFilter(""); setLevel("Feature"); setFile(path); setSymbol(""); };
  return <div className="architecture-browser evidence-pane">
    <aside className="system-index">
      <label>Filter files and symbols<input type="search" value={filter} placeholder="Name or path"
        onChange={e => {setFilter(e.target.value); setFile(""); setSymbol("");}} /></label>
      <div className="system-list">
        {data.systems.map(group => {
          const files = matching.filter(item => group.paths.includes(item.path));
          return files.length > 0 && <div key={group.directory}>
            <button className="directory" onClick={() => {setLevel("System");setFile(files[0].path);}}>
              {group.directory === "." ? "Root files" : group.directory}<span>{files.length}</span>
            </button>
            {files.map(item => <button key={item.path} aria-current={unit.path === item.path ? "true" : undefined}
              onClick={() => { setFile(item.path); setSymbol(""); setLevel("Feature"); }}>
              {item.path.split("/").pop()}<span>{item.symbols.length}</span>
            </button>)}
          </div>;
        })}
      </div>
    </aside>
    <section className="feature-view">
      {unit && system ? <>
        <div className="evidence-row section-controls">
          <div className="level-toggle" role="group" aria-label="Architecture level">
            {(["System", "Feature", "Code"] as const).map(value =>
              <button type="button" key={value} aria-pressed={level === value} onClick={() => setLevel(value)}>{value}</button>)}
          </div>
          <code>{unit.path}</code>
        </div>
        {level === "System" ? <SystemView system={system} navigate={navigate}
          units={data.units.filter(u => system.paths.includes(u.path))} /> :
          level === "Feature" ? <Feature unit={unit} navigate={navigate}
            inspect={id => { setSymbol(id); setFile(unit.path); setLevel("Code"); }} /> :
            current ? <><label>Symbol<select value={current.node_id} onChange={e => setSymbol(e.target.value)}>
              {unit.symbols.map(s => <option key={s.node_id} value={s.node_id}>{s.name} · line {s.line}</option>)}
            </select></label>
              <EvidenceSource snapshot={snapshot} evidence={current.evidence_id} asOf={data.scope.id} />
            </> : <p>No supported symbol to inspect. Select another file.</p>}
      </> : <p role="status">No matching files. Try another name or clear the filter.</p>}
    </section>
  </div>;
}

export function ArchitectureBrowser({snapshot, snapshots}: {snapshot: Snapshot; snapshots: Snapshot[]}) {
  const [asOf, setAsOf] = useState("");
  const [compare, setCompare] = useState("");
  const [view, setView] = useState<Architecture>();
  const [error, setError] = useState("");
  const [revision, reload] = useState(0);
  const other = snapshots.find(s => s.id === compare);
  useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    setError("");
    setView(undefined);
    evidenceRequest(snapshot, "architecture", {as_of: asOf || null, compare: other ? scopeInput(other) : null}, signal)
      .then(result => {
        if (result.comparison?.scope.id !== other?.id || result.comparison?.scope.ref !== other?.ref ||
            result.comparison?.scope.commit_sha !== other?.commit_sha || result.history.some(
              s => s.ref !== snapshot.ref || s.project_id !== snapshot.project_id)) {
          throw new Error("Branch comparison changed. Refresh the branches and try again.");
        }
        if (!signal.aborted) setView(result);
      }).catch(reason => { if (!signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [snapshot, asOf, other, revision]);
  if (error) return <div className="evidence-pane"><p role="alert">{error}</p>
    <button onClick={() => { setAsOf(""); setCompare(""); reload(n => n+1); }}>Return to current revision</button></div>;
  if (!view) return <p className="evidence-pane" role="status">Reading committed files and resolving imports…</p>;
  return <>
    <div className="architecture-controls">
      <label>Revision history<select value={asOf} onChange={e => setAsOf(e.target.value)}>
        <option value="">Current · {snapshot.commit_sha.slice(0, 8)}</option>
        {view.history.filter(s => s.id !== snapshot.id).map(s =>
          <option value={s.id} key={s.id}>Saved · {s.commit_sha.slice(0, 10)}</option>)}
      </select></label>
      <label>Compare with<select value={compare} onChange={e => setCompare(e.target.value)}>
        <option value="">No comparison</option>
        {snapshots.filter(s => s.id !== (asOf || snapshot.id)).map(s =>
          <option value={s.id} key={s.id}>{shortRef(s.ref)} · {s.commit_sha.slice(0, 8)}</option>)}
      </select></label>
      <button onClick={() => exportArchitecture(view)}>Export Markdown</button>
    </div>
    <p className="scope-note">
      {asOf && <strong>Historical revision · {view.scope.commit_sha.slice(0,10)} · Read only · </strong>}
      {view.units.length} indexed files · {view.units.reduce((count,u) => count + u.symbols.length,0)} symbols
      {view.scope.state === "partial" && <strong className="warning"> · Partial index</strong>}
    </p>
    {view.comparison && <BranchDiff diff={view.comparison} />}
    {view.units.length > 0 ? <Explorer key={view.scope.id} snapshot={snapshot} data={view}/> :
      <p role="status" className="evidence-pane">No supported source files found in this revision. Select another branch.</p>}
  </>;
}
