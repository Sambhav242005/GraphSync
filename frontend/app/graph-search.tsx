"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { searchGraph } from "@/lib/client";
import type { GraphNode, GraphSnapshot } from "@/lib/workspace";

export function GraphSearch({ scope, onSelect }: { scope: GraphSnapshot["scope"]; onSelect: (node: GraphNode) => void }) {
  const [query, setQuery] = useState("");
  const [hosted, setHosted] = useState(false);
  const [result, setResult] = useState<Awaited<ReturnType<typeof searchGraph>>>();
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const operation = useRef<AbortController>(null);
  useEffect(() => () => operation.current?.abort(), []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!query.trim() || pending) return;
    const active = new AbortController();
    operation.current = active;
    setResult(undefined);
    setError("");
    setPending(true);
    try {
      const response = await searchGraph(scope, query.trim(), hosted, active.signal);
      if (!active.signal.aborted) setResult(response);
    } catch (reason) {
      if (!active.signal.aborted) setError(reason instanceof Error ? reason.message : "Code search failed.");
    } finally {
      if (!active.signal.aborted) setPending(false);
    }
  }

  return <details className="kg-code-search">
    <summary>Search by concept</summary>
    <form onSubmit={submit} className="kg-code-search-form">
      <label>Search code<input value={query} onChange={event => setQuery(event.target.value)}
        placeholder="e.g. authorization checks" type="search" maxLength={240} required /></label>
      <label className="kg-hosted"><input type="checkbox" checked={hosted} onChange={event => setHosted(event.target.checked)} />
        Use Google AI Studio to rank results</label>
      {hosted && <p className="kg-coverage">Sends the query and selected symbol metadata to Google.</p>}
      <button type="submit" className="kg-button" disabled={pending}>{pending ? "Searching…" : "Search"}</button>
    </form>
    {error && <p className="kg-source-error" role="alert">{error}</p>}
    {result && <>
      <p className="kg-search-status" role="status">{result.hits.length} matches · {result.mode === "hybrid" ? "AI Studio ranking" :
        result.hosted.state !== "not_requested" ? `Local ranking · hosted ${result.hosted.state.replaceAll("_", " ")}` : "Local ranking"}</p>
      <ul className="kg-impact-list" aria-label="Code search results">
        {result.hits.map(({ node }) => <li key={node.id}><button type="button" className="kg-node" onClick={() => onSelect(node)}>
          <span className="kg-node-mark" data-kind={node.kind} aria-hidden="true" /><span><strong>{node.name}</strong><small>{node.path}</small></span>
        </button></li>)}
      </ul>
    </>}
  </details>;
}
