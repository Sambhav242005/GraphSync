"use client";

import { useMemo, useState } from "react";
import type { GraphEdge, GraphNode, GraphSnapshot } from "@/lib/workspace";
import { buildGraphAdjacency, traceGraphImpact, type ImpactDepth, type ImpactDirection } from "./graph-impact";

export function GraphImpactPanel({ graph, selected, onSelect }: {
  graph: GraphSnapshot;
  selected: GraphNode;
  onSelect: (node: GraphNode, edge: GraphEdge) => void;
}) {
  const [direction, setDirection] = useState<ImpactDirection>("incoming");
  const [depth, setDepth] = useState<ImpactDepth>(3);
  const [shown, setShown] = useState(8);
  const adjacency = useMemo(() => buildGraphAdjacency(graph), [graph]);
  const result = useMemo(() => traceGraphImpact(adjacency, selected.id, direction, depth),
    [adjacency, selected.id, direction, depth]);

  return <section className="kg-panel kg-impact" aria-label="Impact analysis">
    <div className="kg-panel-head"><h2>Impact analysis</h2><span>{selected.name}</span></div>
    <div className="kg-impact-body">
      <div className="kg-filters kg-impact-filters">
        <label>Direction<select value={direction} onChange={event => {
          setDirection(event.target.value as ImpactDirection);
          setShown(8);
        }}>
          <option value="incoming">What depends on this</option>
          <option value="outgoing">What this depends on</option>
        </select></label>
        <label>Depth<select value={depth} onChange={event => {
          setDepth(Number(event.target.value) as ImpactDepth);
          setShown(8);
        }}>
          <option value={1}>1 step</option><option value={2}>2 steps</option><option value={3}>3 steps</option>
        </select></label>
      </div>
      <p className="kg-impact-summary" role="status">{result.entries.length} reachable · {result.inspectedEdges} relationships inspected</p>
      {(result.capped || result.graphTruncated) && <p className="kg-coverage">The indexed graph or traversal limit may omit some results.</p>}
      {(result.unresolvedEdges > 0 || result.unattributedUnresolvedEdges > 0) && <p className="kg-coverage">
        {direction === "outgoing" ? `${result.unresolvedEdges} unresolved references along these paths.` :
          `${result.unattributedUnresolvedEdges} unresolved references in this snapshot have unknown targets.`}
      </p>}
      {result.entries.length > 0 ? <ul className="kg-impact-list">
        {result.entries.slice(0, shown).map(({ node, depth: steps, via, heuristicPath }) => <li key={node.id}>
          <button type="button" className="kg-relation" onClick={() => onSelect(node, via)}>
            <span className="kg-relation-kind">{steps} {steps === 1 ? "step" : "steps"} · {via.kind}</span>
            <strong>{node.name}</strong>
            <span className="kg-resolution" data-resolution={heuristicPath ? "heuristic" : "observed"}>
              {heuristicPath ? "Heuristic path" : "Observed path"}
            </span>
          </button>
        </li>)}
      </ul> : <p className="kg-no-span">No resolved nodes in this direction.</p>}
      {result.entries.length > shown && <button type="button" className="kg-button"
        onClick={() => setShown(previous => previous + 8)}>Show more impact</button>}
    </div>
  </section>;
}
