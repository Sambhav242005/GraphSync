"use client";

import { useState } from "react";
import { request, WorkspaceError } from "@/lib/client";
import type { Snapshot } from "@/lib/workspace";
import { api, useResource } from "./studio-data";
import "./living.css";

type ViewInfo = {
  name: string;
  description: string;
  filters: string[];
  max_rows: number;
};

type SqlResult = {
  view: string;
  columns: string[];
  rows: (string | number | null)[][];
  row_count: number;
  truncated: boolean;
  elapsed_ms: number;
  limits: string;
};

export function SqlPanel({ snapshot }: { snapshot: Snapshot }) {
  const views = useResource<ViewInfo[]>(api(snapshot, "sql/views"));
  const [view, setView] = useState("facts");
  const [ref, setRef] = useState(snapshot.ref);
  const [commit, setCommit] = useState(snapshot.commit_sha);
  const [subject, setSubject] = useState("");
  const [status, setStatus] = useState("");
  const [limit, setLimit] = useState(25);
  const [statement, setStatement] = useState("");
  const [result, setResult] = useState<SqlResult>();
  const [error, setError] = useState<{ message: string; code?: string }>();
  const [busy, setBusy] = useState(false);

  const selected = views?.data?.find((item) => item.name === view);

  async function run() {
    if (busy) return;
    setBusy(true);
    setError(undefined);
    setResult(undefined);
    const body: Record<string, string | number> = { view, limit };
    if (statement.trim()) {
      // Raw statements are sent only to prove the server denies them. No write is attempted locally.
      body.statement = statement;
    } else {
      if (ref) body.ref = ref;
      if (commit) body.commit = commit;
      if (subject.trim()) body.subject = subject.trim();
      if (status) body.status = status;
    }
    try {
      setResult(await request<SqlResult>(api(snapshot, "sql/query"), undefined, body));
    } catch (failure) {
      const issue = failure as WorkspaceError;
      setError({ message: issue.message, code: issue.code });
    } finally {
      setBusy(false);
    }
  }

  return <section className="lv-view lv-sql" aria-label="Read-only SQL">
    <header className="lv-header">
      <div>
        <h2>Read-only SQL</h2>
        <p className="lv-caption">Choose an allowlisted, project-scoped view. There is no write path.</p>
      </div>
      <code className="lv-sql-scope" title={snapshot.commit_sha}>{snapshot.commit_sha.slice(0, 12)}</code>
    </header>

    {!views && <p role="status">Loading available views…</p>}
    {views?.error && <p role="alert">{views.error}</p>}

    <div className="lv-sql-form">
      <label>Materialized view
        <select aria-label="Materialized view" value={view} onChange={(event) => {
          setView(event.target.value); setResult(undefined); setError(undefined);
        }}>
          {(views?.data ?? []).map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}
        </select>
      </label>
      <label>Scope ref<input aria-label="Scope ref" value={ref} onChange={(event) => setRef(event.target.value)} /></label>
      <label>Commit<input aria-label="Commit" value={commit} onChange={(event) => setCommit(event.target.value)} /></label>
      <label>Subject<input aria-label="Subject" value={subject} onChange={(event) => setSubject(event.target.value)} /></label>
      <label>Max rows<input aria-label="Max rows" type="number" min={1} max={200} value={limit}
        onChange={(event) => setLimit(Number(event.target.value))} /></label>
      <button type="button" className="lv-button" disabled={busy || !views?.data?.length}
        onClick={() => void run()}>{busy ? "Running…" : "Run query"}</button>
    </div>
    {selected && <p className="lv-caption">{selected.description} · at most {selected.max_rows} rows</p>}

    <details className="lv-sql-advanced">
      <summary>Advanced statement (denial check)</summary>
      <p className="lv-caption">The server rejects every raw statement, including mutations and ATTACH. This field exists to show the denial, not to run SQL.</p>
      <label>Raw statement<input aria-label="Raw statement" value={statement}
        placeholder="DROP TABLE graph_facts" maxLength={200}
        onChange={(event) => setStatement(event.target.value)} /></label>
    </details>

    {error && <p className="lv-error" role="alert">
      {error.code ? `Denied (${error.code}): ` : "Query failed: "}{error.message}</p>}
    {result && <div className="lv-sql-result" role="status">
      <p>{result.row_count} rows · {result.elapsed_ms} ms · {result.limits}</p>
      {result.truncated && <p className="lv-warning">Results were truncated by the row or size limit.</p>}
      {result.rows.length === 0 ? <p className="lv-caption">No rows at this scope.</p> :
        <div className="lv-sql-scroll" tabIndex={0} aria-label="SQL result table">
          <table>
            <thead><tr>{result.columns.map((column) => <th key={column} scope="col">{column}</th>)}</tr></thead>
            <tbody>{result.rows.map((row, index) => <tr key={index}>
              {row.map((value, position) => <td key={position}><code>{value === null ? "—" : String(value)}</code></td>)}
            </tr>)}</tbody>
          </table>
        </div>}
    </div>}
  </section>;
}
