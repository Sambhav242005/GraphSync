import type { GraphEdge, GraphNode, GraphSnapshot } from "@/lib/workspace";

export type ImpactDirection = "incoming" | "outgoing";
export type ImpactDepth = 1 | 2 | 3;

export type GraphAdjacency = {
  readonly nodes: ReadonlyMap<string, GraphNode>;
  readonly incoming: ReadonlyMap<string, readonly GraphEdge[]>;
  readonly outgoing: ReadonlyMap<string, readonly GraphEdge[]>;
  readonly unattributedIncomingEdges: number;
  readonly graphTruncated: boolean;
};

export type ImpactEntry = {
  readonly node: GraphNode;
  readonly depth: ImpactDepth;
  readonly via: GraphEdge;
  readonly predecessorId: string;
  readonly heuristicPath: boolean;
};

export type ImpactLimits = { maxNodes?: number; maxEdges?: number };

export type GraphImpact = {
  readonly entries: readonly ImpactEntry[];
  readonly unresolvedEdges: number;
  readonly unattributedUnresolvedEdges: number;
  readonly inspectedEdges: number;
  readonly capped: boolean;
  readonly graphTruncated: boolean;
};

const adjacencyCache = new WeakMap<GraphSnapshot, GraphAdjacency>();
const defaultNodeLimit = 48;
const maxNodeLimit = 128;
const maxEdgeLimit = 4_096;

function append(map: Map<string, GraphEdge[]>, id: string, edge: GraphEdge) {
  const list = map.get(id);
  if (list) list.push(edge);
  else map.set(id, [edge]);
}

/** Reuse the adjacency while React retains the same immutable revision response. */
export function buildGraphAdjacency(graph: GraphSnapshot): GraphAdjacency {
  const cached = adjacencyCache.get(graph);
  if (cached) return cached;

  const nodes = new Map(graph.nodes.map(node => [node.id, node]));
  const incoming = new Map<string, GraphEdge[]>();
  const outgoing = new Map<string, GraphEdge[]>();
  let unattributedIncomingEdges = 0;
  for (const edge of graph.edges) {
    if (nodes.has(edge.source_id)) append(outgoing, edge.source_id, edge);
    if (edge.target_id && nodes.has(edge.target_id)) append(incoming, edge.target_id, edge);
    else unattributedIncomingEdges++;
  }
  const adjacency = { nodes, incoming, outgoing, unattributedIncomingEdges, graphTruncated: graph.truncated };
  adjacencyCache.set(graph, adjacency);
  return adjacency;
}

function boundedLimit(value: number | undefined, fallback: number, maximum: number): number {
  return value !== undefined && Number.isSafeInteger(value) ? Math.max(0, Math.min(value, maximum)) : fallback;
}

/** Follow only the selected edge direction. Keep one evidence-backed shortest path per node. */
export function traceGraphImpact(
  adjacency: GraphAdjacency,
  selectedId: string,
  direction: ImpactDirection,
  depth: ImpactDepth,
  limits: ImpactLimits = {},
): GraphImpact {
  const maxDepth = boundedLimit(depth, 1, 3);
  const maxNodes = boundedLimit(limits.maxNodes, defaultNodeLimit, maxNodeLimit);
  const maxEdges = boundedLimit(limits.maxEdges, maxEdgeLimit, maxEdgeLimit);
  const connections = direction === "incoming" ? adjacency.incoming : adjacency.outgoing;
  const entries: ImpactEntry[] = [];
  const visited = new Set([selectedId]);
  const queue = adjacency.nodes.has(selectedId) ? [{ id: selectedId, depth: 0, heuristicPath: false }] : [];
  let unresolvedEdges = 0;
  let inspectedEdges = 0;
  let capped = false;

  search: for (let cursor = 0; cursor < queue.length; cursor++) {
    const current = queue[cursor];
    if (current.depth >= maxDepth) continue;
    for (const edge of connections.get(current.id) ?? []) {
      if (inspectedEdges === maxEdges) {
        capped = true;
        break search;
      }
      inspectedEdges++;
      const nextId = direction === "incoming" ? edge.source_id : edge.target_id;
      const node = nextId ? adjacency.nodes.get(nextId) : undefined;
      if (edge.resolution === "unresolved" || !node) {
        unresolvedEdges++;
        continue;
      }
      if (visited.has(node.id)) continue;
      if (entries.length === maxNodes) {
        capped = true;
        continue;
      }

      visited.add(node.id);
      const nextDepth = (current.depth + 1) as ImpactDepth;
      const heuristicPath = current.heuristicPath || edge.resolution === "heuristic";
      entries.push({ node, depth: nextDepth, via: edge, predecessorId: current.id, heuristicPath });
      queue.push({ id: node.id, depth: nextDepth, heuristicPath });
    }
  }

  return {
    entries,
    unresolvedEdges,
    unattributedUnresolvedEdges: direction === "incoming" ? adjacency.unattributedIncomingEdges : 0,
    inspectedEdges,
    capped,
    graphTruncated: adjacency.graphTruncated,
  };
}
