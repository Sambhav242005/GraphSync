const assert = require("node:assert/strict");
const test = require("node:test");
const { buildGraphAdjacency, traceGraphImpact } = require("../app/graph-impact.ts");

function graph(nodeIds, edges, truncated = false) {
  return {
    nodes: nodeIds.map(id => ({
      id, name: id, path: id + ".py", kind: "definition", evidence: null, columns: null,
    })),
    edges: edges.map(([source, target, resolution = "observed"], index) => ({
      source_id: source, target_id: target, resolution, kind: "call", name: "edge-" + index,
      evidence: {
        id: "evidence-" + index, kind: "source",
        span: { path: source + ".py", start_line: index + 1, end_line: index + 1 },
      },
      columns: null,
    })),
    truncated,
  };
}

test("memoizes adjacency for one revision and retains shortest directed evidence through cycles", () => {
  const data = graph(["a", "b", "c", "d", "e"], [
    ["a", "b", "heuristic"], ["a", "c"], ["b", "c"], ["c", "d"], ["d", "a"], ["e", "b"],
  ]);
  const adjacency = buildGraphAdjacency(data);
  assert.equal(buildGraphAdjacency(data), adjacency);
  assert.notEqual(buildGraphAdjacency({ ...data }), adjacency);
  assert.equal(adjacency.incoming.get("b")[1], data.edges[5]);
  const result = traceGraphImpact(adjacency, "a", "outgoing", 3);
  assert.deepEqual(result.entries.map(({ node, depth, predecessorId, heuristicPath }) =>
    [node.id, depth, predecessorId, heuristicPath]), [
    ["b", 1, "a", true], ["c", 1, "a", false], ["d", 2, "c", false],
  ]);
  assert.equal(result.entries[2].via, data.edges[3]);
  assert.equal(result.entries[2].via.evidence.span.start_line, 4);
  assert.deepEqual(traceGraphImpact(adjacency, "a", "incoming", 2).entries.map(item => item.node.id), ["d", "c"]);
  assert.deepEqual(traceGraphImpact(adjacency, "a", "outgoing", 1).entries.map(item => item.node.id), ["b", "c"]);
  assert.deepEqual(traceGraphImpact(adjacency, "a", "incoming", 3).entries.map(item => item.node.id), ["d", "c", "b"]);
});

test("reports unresolved relationships without assuming or inventing a destination", () => {
  const data = graph(["a", "b"], [
    ["a", null, "unresolved"], ["a", "missing"], ["b", "a", "unresolved"], ["absent", "a"],
  ], true);
  const adjacency = buildGraphAdjacency(data);
  const outgoing = traceGraphImpact(adjacency, "a", "outgoing", 3);
  assert.equal(outgoing.entries.length, 0);
  assert.equal(outgoing.unresolvedEdges, 2);
  assert.equal(outgoing.unattributedUnresolvedEdges, 0);
  assert.equal(outgoing.graphTruncated, true);
  const incoming = traceGraphImpact(adjacency, "a", "incoming", 3);
  assert.equal(incoming.entries.length, 0);
  assert.equal(incoming.unresolvedEdges, 2);
  assert.equal(incoming.unattributedUnresolvedEdges, 2);
  assert.equal(incoming.capped, false);
});

test("separately respects node and relationship bounds and propagates heuristic paths", () => {
  const adjacency = buildGraphAdjacency(graph(["a", "b", "c", "d"], [
    ["a", "b", "heuristic"], ["a", "c"], ["b", "d"], ["d", "a"],
  ]));
  const limitedNodes = traceGraphImpact(adjacency, "a", "outgoing", 3, { maxNodes: 2 });
  assert.deepEqual(limitedNodes.entries.map(item => item.node.id), ["b", "c"]);
  assert.equal(limitedNodes.capped, true);
  assert.equal(limitedNodes.inspectedEdges, 3);
  const limitedEdges = traceGraphImpact(adjacency, "a", "outgoing", 3, { maxEdges: 1 });
  assert.deepEqual(limitedEdges.entries.map(item => item.node.id), ["b"]);
  assert.equal(limitedEdges.capped, true);
  assert.equal(limitedEdges.inspectedEdges, 1);
  const exactLimit = traceGraphImpact(adjacency, "a", "outgoing", 1, { maxEdges: 2, maxNodes: 2 });
  assert.equal(exactLimit.entries.length, 2);
  assert.equal(exactLimit.capped, false);
  const path = traceGraphImpact(adjacency, "a", "outgoing", 2).entries.find(item => item.node.id === "d");
  assert.equal(path.via.resolution, "observed");
  assert.equal(path.heuristicPath, true);
});
