"use client";

import { useMemo, useState } from "react";
import type { GraphNode, GraphSnapshot } from "@/lib/workspace";
import { api, query, useResource, type KnowledgeMap } from "./studio-data";
import "./project-graph.css";

type Point = { node: GraphNode; label: string; note: string; detail: string };

function label(path: string) {
  const parts = path.split("/").pop()!.replace(/\.[^.]+$/, "").replace(/[_.-]+/g, " ");
  return parts.charAt(0).toUpperCase() + parts.slice(1);
}

function overview(graph: GraphSnapshot, map?: KnowledgeMap) {
  const nodes = new Map(graph.nodes.map(n => [n.id, n]));
  const files = graph.nodes.filter(n => n.kind === "file");
  const links = new Map(files.map(n => [n.path, new Map<string, Point>()]));
  const features = new Map(files.map(n => [n.path, [] as Point[]]));
  for (const edge of graph.edges) {
    if (!edge.target_id || edge.resolution === "unresolved") continue;
    const from = nodes.get(edge.source_id), to = nodes.get(edge.target_id);
    if (!from || !to || from.path === to.path) continue;
    for (const [path, neighbor] of [[from.path, to], [to.path, from]] as const) {
      const related = links.get(path);
      if (!related || related.has(neighbor.path)) continue;
      const inferred = edge.resolution === "heuristic";
      const note = edge.kind === "import" ? (from.path === path ? "Imports" : "Imported by") : edge.kind;
      related.set(neighbor.path, {
        node: neighbor, label: label(neighbor.path), note,
        detail: (inferred ? "Inferred" : "Observed") + " " + edge.kind + " from " + from.path + " to " + to.path + ".",
      });
    }
  }
  if (map?.ref === graph.scope.ref && map.commit === graph.scope.commit_sha && !map.overlay) {
    const items = new Map(map.items.map(item => [item.id, item]));
    for (const edge of map.items) {
      if (edge.relation !== "implemented_by" || !edge.source || !edge.target) continue;
      const feature = items.get(edge.source), node = nodes.get(edge.target);
      if (feature?.kind !== "feature" || !feature.model || feature.status === "disputed" || !node ||
          node.path !== feature.path || node.evidence?.content_hash !== feature.content_hash) continue;
      features.get(node.path)?.push({ node, label: feature.name, note: "Inferred feature", detail: feature.description });
    }
  }
  const rank = (file: GraphNode) => links.get(file.path)!.size * 10 + Math.min(9, features.get(file.path)!.length);
  files.sort((a, b) => rank(b) - rank(a) || a.path.localeCompare(b.path));
  const tests = graph.nodes.filter(node => node.kind === "test");
  const testPaths = new Set(tests.map(node => node.path));
  const components = files.filter(file => !testPaths.has(file.path)).map(file => {
    const first = features.get(file.path)?.[0];
    if (first) return { ...first, note: file.path + " · Inferred" };
    const route = graph.nodes.find(n => n.path === file.path && n.kind === "route");
    return { node: route ?? file, label: route?.name ?? label(file.path), note: file.path,
      detail: route ? "Route declared in " + file.path : "Source file in this revision." };
  });
  const cases = tests.map(node => ({
    node, label: node.name, note: "Test case", detail: "This test describes expected behavior. Check Verification for its result.",
  }));
  return { files, links, features, components, cases };
}

export function ProjectGraph({ graph, projectName, inspect }: {
  graph: GraphSnapshot; projectName: string; inspect: (node: GraphNode) => void;
}) {
  const scope = graph.scope;
  const url = !scope.overlay_hash ? query(api(scope, "knowledge/map"), { ref: scope.ref, commit: scope.commit_sha }) : undefined;
  const resource = useResource<KnowledgeMap>(url);
  const { files, links, features, components, cases: tests } = useMemo(() => overview(graph, resource?.data), [graph, resource?.data]);
  const [fileId, setFileId] = useState("");
  const [selected, setSelected] = useState("");
  const [page, setPage] = useState([0, 0]);
  const whole = !fileId && files.length > 1;
  const file = files.find(n => n.id === fileId) ?? files[0];
  if (!file) return null;
  const local = graph.nodes.filter(n => n.path === file.path && n.kind !== "file");
  const points = (nodes: GraphNode[]): Point[] => nodes.map(node => ({
    node, label: node.name, note: node.kind === "test" ? "Test case" : node.kind === "route" ? "Route" : "Definition",
    detail: "Recorded in " + node.path + " at this revision.",
  }));
  const inferred = features.get(file.path)!;
  const related = Array.from(links.get(file.path)!.values());
  const cases = local.filter(node => node.kind === "test" || node.kind === "route");
  const left = whole ? components : inferred.length ? inferred : points(cases.length ? cases : local);
  const right = whole ? tests : related.length ? related : points(local.filter(n => !left.some(p => p.node.id === n.id)));
  const groups = [left, right];
  const visible = groups.map((items, side) => items.slice(page[side] * 5, page[side] * 5 + 5));
  const active = visible.flat().find(p => p.node.id + p.label === selected) ?? visible.flat()[0];
  function choose(id: string) { setFileId(id); setSelected(""); setPage([0, 0]); }
  function branch(side: number) {
    const caption = whole ? (side === 0 ? "Application" : "Test cases") : side === 0 ? inferred.length ? "Features" : cases.length ? "Tests and routes" : "Inside this file"
      : related.length ? "Related files" : "Other definitions";
    return <div className="pg-branch" data-side={side} role="group" aria-label={caption}>
      <h3>{caption}{groups[side].length > 5 && <button type="button" aria-label={"Next " + caption.toLowerCase()}
        onClick={() => {
          const next = (page[side] + 1) % Math.ceil(groups[side].length / 5);
          setPage(page.map((value, i) => i === side ? next : value));
          const point = groups[side][next * 5];
          setSelected(point.node.id + point.label);
        }}>{page[side] * 5 + 1}–{page[side] * 5 + visible[side].length} of {groups[side].length} ›</button>}</h3>
      {visible[side].map((point, i) => <div className="pg-leaf" key={i}>
        <button type="button" aria-pressed={active === point} onClick={() => setSelected(point.node.id + point.label)}>
          <small>{point.note}</small><strong>{point.label}</strong>
        </button>
      </div>)}
      {!visible[side].length && <p>No other indexed connections</p>}
    </div>;
  }
  const neighbor = files.find(n => n.path === active?.node.path && (whole || n.id !== file.id));
  return <section className="pg" aria-label="Project overview">
    <div className="pg-board">
      {branch(0)}
      <div className="pg-center">
        <small>{whole ? `${files.length} files · ${tests.length} tests` : projectName}</small>
        <strong>{whole ? projectName : label(file.path)}</strong>
        <select aria-label="Explore a source file" value={whole ? "" : file.id} onChange={e => choose(e.target.value)}>
          {files.length > 1 && <option value="">Whole project</option>}
          {files.map(n => <option key={n.id} value={n.id}>{n.path}</option>)}
        </select>
      </div>
      {branch(1)}
    </div>
    {active && <div className="pg-detail">
      <div aria-live="polite">
        <strong>{active.label}</strong>
        <p>{active.detail}</p>
        <code>{active.node.path} · Line {active.node.evidence?.span?.start_line ?? "unknown"}</code>
      </div>
      <div className="kg-controls">
        {neighbor && <button type="button" className="kg-button" onClick={() => choose(neighbor.id)}>Explore file</button>}
        <button type="button" className="kg-button kg-primary" onClick={() => inspect(active.node)}>Inspect source</button>
      </div>
    </div>}
    {resource?.error && <p className="kg-coverage">Feature labels unavailable. Showing indexed source connections.</p>}
  </section>;
}
