"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { boardChat, evidenceRequest, scopeInput } from "@/lib/client";
import type { components } from "@/lib/api.generated";
import type { Snapshot } from "@/lib/workspace";
import { RoutingInfo } from "./board-chat";
import { ClarificationInbox } from "./workforce";
import { EvidenceSource } from "./evidence-source";

type Schema = components["schemas"];
type Fact = Schema["Fact"];

function useFacts(snapshot: Snapshot) {
  const [facts, setFacts] = useState<Schema["Facts"]>();
  const [error, setError] = useState("");
  const [revision, reload] = useState(0);
  useEffect(() => {
    const aborter = new AbortController();
    setError("");
    evidenceRequest(snapshot, "facts", {}, aborter.signal)
      .then(data => { if (!aborter.signal.aborted) setFacts(data); })
      .catch(reason => { if (!aborter.signal.aborted) setError(reason.message); });
    return () => aborter.abort();
  }, [snapshot, revision]);
  return {facts, setFacts, error, refresh: () => reload(n => n+1)};
}

function RecordLine({ fact, edit, disabled }: { fact: Fact; disabled?: boolean; edit?: (fact: Fact, retract: boolean) => void }) {
  const scope = fact.visibility === "project" ? "across the project" : "on this revision";
  return <article className="fact-line">
    <div className="evidence-row">
      <h3>{fact.topic}</h3>
      <span className="fact-status" data-status={fact.status}>{fact.status[0].toUpperCase() + fact.status.slice(1)}</span>
    </div>
    <p>{fact.text}</p>
    <small>{fact.visibility === "project" ? "All branches" : "This revision"} · {new Date(fact.created_at).toLocaleString()}</small>
    <div className="evidence-row">
      <details><summary>Evidence {fact.evidence_id.slice(0, 8)}</summary>
        <code>{fact.evidence_id}</code>
        <small>Source snapshot · {fact.origin}</small>
        {fact.task_id && <small>Task · {fact.task_id}</small>}
        {fact.attempt_id && <small>Attempt · {fact.attempt_id}</small>}
      </details>
      {edit && <div className="line-actions">
        <button disabled={disabled} aria-label={"Revise " + fact.topic + " " + scope} onClick={() => edit(fact, false)}>Revise</button>
        <button disabled={disabled} aria-label={"Retract " + fact.topic + " " + scope} onClick={() => edit(fact, true)}>Retract</button>
      </div>}
    </div>
  </article>;
}

export function Decisions({snapshot}: {snapshot: Snapshot}) {
  const {facts, setFacts, error, refresh} = useFacts(snapshot);
  const [edit, setEdit] = useState<Fact>();
  const [retract, setRetract] = useState(false);
  const [topic, setTopic] = useState("");
  const [text, setText] = useState("");
  const [project, setProject] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const editor = useRef<HTMLTextAreaElement>(null);
  const approve = useRef<HTMLButtonElement>(null);
  function change(fact?: Fact, withdraw=false) {
    if (busy) return;
    setEdit(fact); setTopic(fact?.topic || ""); setText(fact?.text || "");
    setProject(fact?.visibility === "project"); setRetract(withdraw); setFailure("");
    if (fact) requestAnimationFrame(() => (withdraw ? approve : editor).current?.focus());
  }
  async function save(event: FormEvent) {
    event.preventDefault();
    if (busy || !facts || !topic.trim() || !text.trim()) return;
    setBusy(true); setFailure("");
    const visibility = project ? "project" : "revision";
    const prior = facts.history.find(item => item.status === "retracted" && item.visibility === visibility &&
      item.topic.toLocaleLowerCase() === topic.trim().toLocaleLowerCase());
    try {
      const updated = await evidenceRequest(snapshot, "decide", {topic, text, visibility, retract,
        previous_id: edit?.id ?? prior?.id});
      setFacts(updated);
      setEdit(undefined); setTopic(""); setText(""); setProject(false); setRetract(false);
      refresh();
    } catch (reason) { setFailure((reason as Error).message); }
    finally { setBusy(false); }
  }
  const active = facts?.facts.filter(item => item.predicate === "intent.decision") || [];
  const requirements = facts?.facts.filter(f => f.predicate.startsWith("intent.") && f.predicate !== "intent.decision") || [];
  return <div className="evidence-column">
    <ClarificationInbox snapshot={snapshot} onReply={refresh} />
    <div className="evidence-grid decisions-grid">
    <form className="evidence-pane evidence-form" onSubmit={save}>
      <h2>{retract ? "Retract decision" : edit ? "Revise decision" : "New decision"}</h2>
      <p>{retract ? "Workers will stop using this decision at the next turn. Earlier versions remain in history." :
        "Approved decisions reach affected workers on their next turn. Never include secrets or credentials."}</p>
      <label>Decision topic<input required disabled={!!edit || busy} value={topic} maxLength={100}
        placeholder="For example, sign-in method" onChange={e => setTopic(e.target.value)} /></label>
      <label>Decision text<textarea required rows={5} disabled={retract || busy} value={text} ref={editor} maxLength={1600}
        placeholder="Describe the requirement and why it matters." onChange={e => setText(e.target.value)} /></label>
      <label className="inline-option"><input type="checkbox" checked={project} disabled={!!edit || busy}
        onChange={e => setProject(e.target.checked)} />Share across all branches</label>
      <small>{project ? "This applies to the entire project, including future revisions." :
        "Only applies at commit " + snapshot.commit_sha.slice(0,10) + " on the selected branch."}</small>
      {failure && <p role="alert">{failure}</p>}
      <div className="line-actions">
        <button className={retract ? "danger-action" : "solid-action"} type="submit" ref={approve}
          disabled={!facts || busy || !topic.trim() || !text.trim() || !!error}>
          {busy ? "Saving…" : retract ? "Confirm retraction" : edit ? "Approve revision" : "Approve decision"}
        </button>
        {edit && <button type="button" disabled={busy} onClick={() => change()}>Cancel</button>}
      </div>
    </form>
    <section className="evidence-pane">
      <div className="evidence-row"><h2>Active decisions</h2><button type="button" disabled={busy}
        onClick={() => {change(); refresh();}}>Refresh records</button></div>
      {error ? <p role="alert">{error}</p> : !facts ? <p role="status">Loading decisions…</p> :
        !active.length ? <p className="empty-notice">No active decisions at this revision.</p> : <>
          {active.some(f => f.status === "disputed") && <p className="warning">
            These decisions conflict. Revise or retract one before running affected tasks.</p>}
          {active.map(fact => <RecordLine key={fact.id} fact={fact} edit={change} disabled={busy}/>)}
        </>}
      <details className="unit-section"><summary>Approved task requirements and answers ({requirements.length})</summary>
        {requirements.map(f => <RecordLine fact={f} key={f.id} />)}
      </details>
      <details className="unit-section"><summary>Decision history ({facts?.history.length ?? 0})</summary>
        {facts?.history.map(f => <RecordLine fact={f} key={f.id}/>)}
      </details>
    </section>
    </div>
  </div>;
}

function Ask({ snapshot }: { snapshot: Snapshot }) {
  const [layer, setLayer] = useState<Schema["Conversation"]["layer"]>("auto");
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<Schema["ChatResult"]>();
  const [citation, setCitation] = useState("");
  const [error, setError] = useState("");
  async function ask(event: FormEvent) {
    event.preventDefault();
    if (busy || !question.trim()) return;
    setBusy(true); setAnswer(undefined); setError(""); setCitation("");
    try {
      const result = await boardChat(snapshot.project_id, {...scopeInput(snapshot), repository:true, layer,
        messages:[{role:"user",text:question.trim()}]});
      if (result.action !== "none" || result.sources.some(s => s.commit !== snapshot.commit_sha)) {
        throw new Error("The answer was outside the selected revision. Refresh branches.");
      }
      setAnswer(result);
    } catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  }
  return <section className="evidence-pane">
    <form onSubmit={ask} className="evidence-form">
      <div className="evidence-row"><h2>Ask about this revision</h2><small>Read only</small></div>
      <label>Ask a question<textarea value={question} maxLength={2000} rows={3} disabled={busy}
        onChange={e => setQuestion(e.target.value)} placeholder="How does login work? Which checks failed?" /></label>
      <div className="evidence-row end-aligned">
        <label>Evidence type<select value={layer} disabled={busy}
          onChange={e => {setLayer(e.target.value as typeof layer); setAnswer(undefined); setCitation("");}}>
          <option value="auto">Automatic</option><option value="source">Source code · Codex</option>
          <option value="semantic">Static explanations</option><option value="intentional">Requirements and decisions</option>
          <option value="operational">Check results</option>
        </select></label>
        <button className="solid-action" type="submit" disabled={busy || !question.trim()}>{busy ? "Looking up evidence…" : "Ask"}</button>
      </div>
    </form>
    {error && <p role="alert">{error}</p>}
    {answer && <div className="answer-section unit-section">
      <p aria-live="polite" className={answer.insufficient ? "warning" : undefined}>{answer.message}</p>
      {answer.findings.map(f => f.path ?
        <button className="link-action" key={f.evidence_id} type="button" onClick={() => setCitation(f.evidence_id)}>
          Open {f.path} · line {f.line}</button> :
        <small key={f.evidence_id}>{f.status} · {f.visibility === "project" ? "Project" : "Revision"} · {f.evidence_id.slice(0,12)}</small>)}
      {citation && <EvidenceSource snapshot={snapshot} evidence={citation} />}
      {answer.sources.map(source => <details key={source.evidence_id}>
        <summary>{source.path} · lines {source.start}–{source.end}</summary><pre tabIndex={0}>{source.excerpt}</pre>
      </details>)}
      <RoutingInfo trace={answer.routing} />
    </div>}
  </section>;
}

function QueryPanel({snapshot}: {snapshot: Snapshot}) {
  const [sql, setSql] = useState("SELECT kind, count(*) AS total\nFROM symbols\nGROUP BY kind ORDER BY total DESC");
  const [busy, setBusy] = useState(false);
  const [data, setData] = useState<Schema["QueryResult"]>();
  const [error, setError] = useState("");
  async function run(event: FormEvent) {
    event.preventDefault();
    if (busy || !sql.trim()) return;
    setBusy(true); setData(undefined); setError("");
    try { setData(await evidenceRequest(snapshot, "query", {sql})); }
    catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  }
  return <section className="evidence-pane">
    <div className="evidence-row"><h2>Query the graph</h2><small>Up to 100 rows</small></div>
    <p>Run a single SELECT against this revision.</p>
    <details className="table-definitions"><summary>Available tables</summary>
      <code>symbols (id, kind, name, path, line, evidence_id)</code>
      <code>links (source_id, target_id, kind, name, resolution, evidence_id)</code>
      <code>features (path, feature, summary, status, digest, evidence_id)</code>
      <code>facts (layer, predicate, topic, details, status, visibility, evidence_id)</code>
    </details>
    <form className="evidence-form" onSubmit={run}>
      <label>SQL statement<textarea rows={5} className="sql-editor" maxLength={2048} value={sql}
        disabled={busy} onChange={e => {setSql(e.target.value); setData(undefined); setError("");}} spellCheck={false}/></label>
      <button type="submit" className="solid-action" disabled={busy || !sql.trim()}>{busy ? "Querying…" : "Run query"}</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {data && <div className="result-table" tabIndex={0} role="region" aria-label="Query results">
      <table><caption>{data.rows.length} rows returned{data.truncated && " · Result limit reached"}</caption>
        <thead><tr>{data.columns.map((name, i) => <th key={i}>{name}</th>)}</tr></thead>
        <tbody>{data.rows.map((row, i) => <tr key={i}>
          {row.map((cell, j) => <td key={j}>{cell === null ? "NULL" : String(cell)}</td>)}</tr>)}</tbody>
      </table>
    </div>}
  </section>;
}

export function EvidenceSearch({snapshot}: {snapshot: Snapshot}) {
  const {facts, error, refresh} = useFacts(snapshot);
  const observations = facts?.facts.filter(f => f.layer === "operational") ?? [];
  return <div className="evidence-grid">
    <div className="evidence-column">
      <Ask snapshot={snapshot} />
      <section className="evidence-pane">
        <div className="evidence-row"><h2>Check history</h2>
          <button onClick={refresh}>Refresh checks</button></div>
        {error ? <p role="alert">{error}</p> : !facts ? <p>Loading checks…</p> :
          !observations.length ? <p>No recorded checks for this input revision.</p> :
          observations.map(f => <RecordLine fact={f} key={f.id} />)}
        {!!facts?.candidates.length && <details className="unit-section"><summary>Unapproved note suggestions</summary>
          {facts.candidates.map((c, i) => <p key={i}>{c.predicate} · {JSON.stringify(c.value)}
            <small>Evidence {c.evidence_id.slice(0,12)}</small></p>)}
        </details>}
      </section>
    </div>
    <QueryPanel snapshot={snapshot}/>
  </div>;
}
