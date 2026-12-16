"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { indexGraph, readGraph } from "@/lib/client";
import type { GraphEdge, GraphNode, GraphSnapshot, Snapshot } from "@/lib/workspace";
import { ProjectGraph } from "./project-graph";
import { GraphMap, primaryGraphNode } from "./graph-map";
import { GraphImpactPanel } from "./graph-impact-panel";
import { GraphSource } from "./graph-source";
import { GraphSearch } from "./graph-search";
import "./graph.css";

type GraphResult = { graph: GraphSnapshot } | { error: string };
type GraphRequest = { index: boolean };
type Relationship = { edge: GraphEdge; position: number; neighbor: GraphNode | undefined };

const nodePageSize = 48;
const relationshipPageSize = 12;
const nodeTypes: Record<GraphNode["kind"], string> = {
  file: "File", definition: "Definition", route: "Route", test: "Test",
};
const relationshipTypes: Record<GraphEdge["kind"], string> = {
  contains: "Contains", import: "Import", export: "Export", call: "Call", render: "Renders", route: "Route", test: "Test",
};
const resolutions: Record<GraphEdge["resolution"], string> = {
  observed: "Observed", heuristic: "Heuristic", unresolved: "Unresolved",
};

export function Graph({ snapshot, projectName = "Project" }: { snapshot: Snapshot; projectName?: string }) {
  const [request, setRequest] = useState<GraphRequest>({ index: false });
  const [result, setResult] = useState<GraphResult>();

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const load = request.index ? indexGraph : readGraph;
    load(snapshot, signal)
      .then((graph) => {
        if (!signal.aborted) setResult({ graph });
      })
      .catch((error: Error) => {
        if (!signal.aborted) setResult({ error: error.message });
      });
    return () => controller.abort();
  }, [request, snapshot]);

  function reload(index: boolean) {
    setResult(undefined);
    setRequest({ index });
  }

  const graph = result && "graph" in result ? result.graph : undefined;
  const indexed = graph?.scope.state === "ready" || graph?.scope.state === "partial";
  return <section className="kg-view" aria-label="Structural knowledge graph">
    <div className="kg-toolbar">
      <h2>{projectName} overview</h2>
      <div className="kg-controls">
        <Link className="kg-button" href={{ pathname: `/projects/${snapshot.project_id}/feature-map`, query: { ref: snapshot.ref } }}>Open feature map</Link>
        <button type="button" className="kg-button" disabled={!result} onClick={() => reload(false)}>Refresh graph</button>
        {!indexed && <button type="button" className="kg-button kg-primary" disabled={!result}
          onClick={() => reload(true)}>Index revision</button>}
      </div>
    </div>
    {!result && <div className="kg-empty" role="status">
      <h2>{request.index ? "Indexing committed source…" : "Loading graph…"}</h2>
    </div>}
    {result && "error" in result && <div className="kg-empty kg-error" role="alert">
      <h2>Graph unavailable</h2>
      <p>{result.error}</p>
    </div>}
    {graph?.scope.state === "pending" && <div className="kg-empty">
      <h2>This revision is not indexed</h2>
      <p>Index the selected commit to see its code structure. This reads committed source from Git.</p>
    </div>}
    {graph?.scope.state === "unavailable" && <div className="kg-empty kg-error" role="alert">
      <h2>Index unavailable</h2>
      <p>Refresh the branch selection or try indexing the selected commit again.</p>
    </div>}
    {graph && indexed && <GraphExplorer graph={graph} projectName={projectName} />}
  </section>;
}

function GraphExplorer({ graph, projectName }: { graph: GraphSnapshot; projectName: string }) {
  const inspector = useRef<HTMLElement>(null);
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState<GraphNode["kind"] | "">("");
  const [shown, setShown] = useState(nodePageSize);
  const [nodeId, setNodeId] = useState(() => primaryGraphNode(graph)?.id);
  const [edgePosition, setEdgePosition] = useState<number>();
  const [impactEvidence, setImpactEvidence] = useState<GraphEdge>();
  const nodes = new Map(graph.nodes.map((node) => [node.id, node]));
  const central = (nodeId && nodes.get(nodeId)) || graph.nodes[0];
  const search = query.trim().toLowerCase();
  const matches = graph.nodes.filter((node) => (!kind || node.kind === kind) &&
    (!search || node.name.toLowerCase().includes(search) || node.path.toLowerCase().includes(search)));
  const partial = graph.truncated || graph.scope.state === "partial";

  function focusNode(node: GraphNode) {
    setNodeId(node.id);
    setEdgePosition(undefined);
    setImpactEvidence(undefined);
  }

  const outbound: Relationship[] = [];
  const inbound: Relationship[] = [];
  if (central) {
    graph.edges.forEach((edge, position) => {
      if (edge.source_id === central.id) {
        outbound.push({ edge, position, neighbor: edge.target_id ? nodes.get(edge.target_id) : undefined });
      } else if (edge.target_id === central.id) {
        inbound.push({ edge, position, neighbor: nodes.get(edge.source_id) });
      }
    });
  }
  const relationship = edgePosition === undefined ? undefined :
    [...inbound, ...outbound].find(({ position }) => position === edgePosition);
  const selectedEdge = impactEvidence ?? relationship?.edge;
  const evidence = selectedEdge?.evidence ?? central?.evidence;
  const columns = selectedEdge ? selectedEdge.columns : central?.columns;
  const span = evidence?.span;

  return <>
    {central && <ProjectGraph graph={graph} projectName={projectName} inspect={node => {
      focusNode(node);
      inspector.current?.focus({ preventScroll: true });
      inspector.current?.scrollIntoView({ block: "start" });
    }} />}
    <h2>Code structure</h2>
    <div className="kg-summary" role="status">
      <span>{graph.nodes.length} {graph.nodes.length === 1 ? "node" : "nodes"}</span>
      <span>{graph.edges.length} {graph.edges.length === 1 ? "relationship" : "relationships"}</span>
      <span className="kg-index-state" data-partial={partial}>{partial ? "Partial coverage" : "Indexed"}</span>
    </div>
    {partial && <p className="kg-coverage">Some files or relationships are outside the indexed view.</p>}
    {!central ? <div className="kg-empty"><h2>No indexed code</h2>
      <p>The index returned no supported code nodes for this commit.</p></div> :
      <div className="kg-layout">
        <GraphMap graph={graph} selected={central.id} onSelect={focusNode} />
        <section className="kg-panel kg-node-panel" aria-label="Node browser">
          <div className="kg-panel-head">
            <h2>Nodes</h2>
            <span>{matches.length} {matches.length === 1 ? "match" : "matches"}</span>
          </div>
          <GraphSearch scope={graph.scope} onSelect={focusNode} />
          <div className="kg-filters">
            <label>Find a node<input type="search" placeholder="Name or path" value={query}
              onChange={(event) => { setQuery(event.target.value); setShown(nodePageSize); }} /></label>
            <label>Node type<select value={kind} onChange={(event) => {
              setKind(event.target.value as GraphNode["kind"] | "");
              setShown(nodePageSize);
            }}>
              <option value="">All types</option>
              {Object.entries(nodeTypes).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select></label>
          </div>
          {matches.length === 0 ? <p className="kg-no-matches">No nodes match your filters.</p> :
            <ul className="kg-node-list" role="list" aria-label="Graph nodes">
              {matches.slice(0, shown).map((node) => <li key={node.id}>
                <button type="button" className="kg-node" aria-pressed={central.id === node.id} onClick={() => focusNode(node)}>
                  <span className="kg-node-mark" data-kind={node.kind} aria-hidden="true" />
                  <span>
                    <strong>{node.name}</strong>
                    <small>{nodeTypes[node.kind]}{node.name === node.path ? "" : ` · ${node.path}`}</small>
                  </span>
                </button>
              </li>)}
            </ul>}
          {matches.length > shown && <div className="kg-panel-foot">
            <button type="button" className="kg-button" onClick={() => setShown((value) => value + nodePageSize)}>
              Show more nodes
            </button>
          </div>}
        </section>

        <section className="kg-panel kg-neighborhood-panel" aria-label="Graph neighborhood">
          <div className="kg-panel-head">
            <h2>Relationships</h2>
            <span>{outbound.length + inbound.length} connected</span>
          </div>
          {inbound.length + outbound.length > 0 ?
              <div className="kg-neighborhood" data-split={inbound.length > 0 && outbound.length > 0}>
                {inbound.length > 0 && <RelationshipList key={`${central.id}-in`} title="Incoming"
                  relationships={inbound} active={edgePosition} onSelect={(position) => {
                    setImpactEvidence(undefined); setEdgePosition(position);
                  }} />}
                {outbound.length > 0 && <RelationshipList key={`${central.id}-out`} title="Outgoing"
                  relationships={outbound} active={edgePosition} onSelect={(position) => {
                    setImpactEvidence(undefined); setEdgePosition(position);
                  }} />}
              </div> :
              <p className="kg-no-relations">No indexed relationships for this node.</p>}
        </section>

        <aside ref={inspector} tabIndex={-1} className="kg-panel kg-evidence" aria-label="Source evidence">
          <div className="kg-panel-head"><h2>Source evidence</h2>
            {selectedEdge && <span className="kg-resolution" data-resolution={selectedEdge.resolution}>
              {resolutions[selectedEdge.resolution]}
            </span>}
          </div>
          <div className="kg-evidence-body">
            <h3>{selectedEdge ? selectedEdge.name : central.name}</h3>
            <p>{selectedEdge ? relationshipTypes[selectedEdge.kind] : nodeTypes[central.kind]}</p>
            {selectedEdge?.resolution === "unresolved" && <p className="kg-coverage">
              The reference has no resolved target in this index.
            </p>}
            {span ? <div className="kg-source">
              <code>{span.path}</code>
              <span>{span.start_line === span.end_line ? `Line ${span.start_line}` : `Lines ${span.start_line}–${span.end_line}`}</span>
              {columns && <span>UTF-8 offsets {columns.start_utf8}–{columns.end_utf8}</span>}
            </div> :
              <p className="kg-no-span">No source span was indexed for this node.</p>}
            <dl className="kg-provenance">
              <div><dt>Commit</dt><dd><code title={graph.scope.commit_sha}>{graph.scope.commit_sha.slice(0, 12)}</code></dd></div>
              {evidence && <div><dt>Content hash</dt><dd><code>{evidence.content_hash}</code></dd></div>}
            </dl>
            {span && evidence && <GraphSource key={evidence.id} scope={graph.scope} evidenceId={evidence.id} />}
            {selectedEdge && <div className="kg-evidence-actions">
              {relationship?.neighbor && relationship.neighbor.id !== central.id && <button
                type="button" className="kg-button" onClick={() => focusNode(relationship.neighbor!)}
              >Explore {relationship.neighbor.name}</button>}
              <button type="button" className="kg-button" onClick={() => {
                setEdgePosition(undefined); setImpactEvidence(undefined);
              }}>View node evidence</button>
            </div>}
          </div>
        </aside>
        <GraphImpactPanel key={central.id} graph={graph} selected={central} onSelect={(node, edge) => {
          setEdgePosition(undefined);
          setImpactEvidence(edge);
          setNodeId(node.id);
        }} />
      </div>}
  </>;
}

function RelationshipList({ title, relationships, active, onSelect }: {
  title: string;
  relationships: Relationship[];
  active?: number;
  onSelect: (position: number) => void;
}) {
  const [shown, setShown] = useState(relationshipPageSize);
  return <section className="kg-relation-group" aria-label={`${title} relationships`}>
    <h3>{title}</h3>
    <ul>
      {relationships.slice(0, shown).map(({ edge, position, neighbor }) => <li key={position}>
        <button type="button" className="kg-relation" aria-pressed={active === position} onClick={() => onSelect(position)}>
          <span className="kg-relation-kind">{relationshipTypes[edge.kind]}</span>
          <strong>{neighbor?.name ?? edge.name}</strong>
          <span className="kg-resolution" data-resolution={edge.resolution}>{resolutions[edge.resolution]}</span>
        </button>
      </li>)}
    </ul>
    {relationships.length > shown && <button type="button" className="kg-button"
      onClick={() => setShown((count) => count + relationshipPageSize)}>Show more {title.toLowerCase()}</button>}
  </section>;
}
