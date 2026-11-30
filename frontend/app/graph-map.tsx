"use client";

import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import type { GraphNode, GraphSnapshot } from "@/lib/workspace";

const overviewLimit = 72;
const focusedLimit = 32;
const directoryLimit = 7;
const previewRows = 4;
const headerHeight = 52;
const rowHeight = 32;
const moreHeight = 32;

function directory(path: string) {
  const segments = path.split("/");
  const depth = segments[1] === "app" || segments[1] === "src" ? 3 : 2;
  return segments.slice(0, Math.min(depth, segments.length - 1)).join("/") || "Root files";
}

function mapLayout(graph: GraphSnapshot, focus?: string) {
  const connected = new Map<string, Set<string>>();
  for (const edge of graph.edges) {
    if (!edge.target_id || edge.target_id === edge.source_id) continue;
    for (const [id, neighbor] of [[edge.source_id, edge.target_id], [edge.target_id, edge.source_id]]) {
      const neighbors = connected.get(id) ?? new Set<string>();
      neighbors.add(neighbor);
      connected.set(id, neighbors);
    }
  }

  const related = focus ? connected.get(focus) : undefined;
  const groups = new Map<string, GraphNode[]>();
  for (const node of graph.nodes) {
    if (focus && node.id !== focus && !related?.has(node.id)) continue;
    const key = directory(node.path);
    const group = groups.get(key) ?? [];
    group.push(node);
    groups.set(key, group);
  }
  const degree = (id: string) => connected.get(id)?.size ?? 0;
  const order = (a: GraphNode, b: GraphNode) => Number(b.id === focus) - Number(a.id === focus) ||
    degree(b.id) - degree(a.id) || a.path.localeCompare(b.path) || a.name.localeCompare(b.name);
  const coverage = new Map([...groups].map(([name, nodes]) => [name, nodes.filter(node => connected.has(node.id)).length]));
  const ranked = [...groups].sort(([a, left], [b, right]) => coverage.get(b)! - coverage.get(a)! ||
    right.length - left.length || a.localeCompare(b));
  const lanes = ranked.slice(0, directoryLimit);
  const excluded = new Set(ranked.slice(directoryLimit).flatMap(([, nodes]) => nodes.map(node => node.id)));
  if (focus && excluded.has(focus)) {
    const containing = ranked.find(([, nodes]) => nodes.some(node => node.id === focus));
    if (containing) lanes[lanes.length - 1] = containing;
  }
  const limit = focus ? focusedLimit : overviewLimit;
  const take = Math.floor(limit / Math.max(1, lanes.length));
  const candidates = lanes.map(([, all]) => [...all].sort(order));
  const hubNeighbors = new Set(candidates.flatMap(([hub]) => [...(connected.get(hub.id) ?? [])]));
  const zones = lanes.map(([name], slot) => {
    const [hub, ...remaining] = candidates[slot];
    const nodes = [hub];
    const neighbors = new Set(connected.get(hub.id));
    while (nodes.length < take && remaining.length) {
      const next = Math.max(0, remaining.findIndex(node => neighbors.has(node.id) || hubNeighbors.has(node.id)));
      const [node] = remaining.splice(next, 1);
      nodes.push(node);
      for (const relatedId of connected.get(node.id) ?? []) neighbors.add(relatedId);
    }
    return { name, nodes };
  });
  const points = zones.flatMap(zone => zone.nodes);
  const visible = new Set(points.map(node => node.id));
  const paths = new Map<string, { from: string; to: string; heuristic: boolean }>();
  for (const edge of graph.edges) {
    const from = edge.source_id;
    const to = edge.target_id;
    if (!to || from === to || !visible.has(from) || !visible.has(to)) continue;
    const key = [from, to].sort().join(":");
    const heuristic = edge.resolution === "heuristic";
    const existing = paths.get(key);
    if (!existing || (existing.heuristic && !heuristic)) paths.set(key, { from, to, heuristic });
  }
  return { points, links: [...paths.values()], zones };
}

export function primaryGraphNode(graph: GraphSnapshot) {
  const { points, links } = mapLayout(graph);
  const degree = new Map<string, number>();
  for (const { from, to } of links) {
    for (const id of [from, to]) degree.set(id, (degree.get(id) ?? 0) + 1);
  }
  const ranked = points.sort((a, b) => (degree.get(b.id) ?? 0) - (degree.get(a.id) ?? 0));
  return ranked.find(node => node.kind === "definition" && degree.has(node.id)) ?? ranked[0] ?? graph.nodes[0];
}

type Anchor = { x: number; y: number; side: number };

function wire(from: Anchor, to: Anchor, track: number) {
  const mid = (from.x + to.x) / 2;
  const lane = from.side === to.side ? from.x + from.side * (14 + track * 4) : mid + (track - 2) * 5;
  const dy = to.y - from.y;
  const turn = Math.min(8, Math.abs(dy) / 2);
  const a = Math.sign(lane - from.x) * turn;
  const b = Math.sign(to.x - lane) * turn;
  const down = Math.sign(dy) * turn;
  return `M ${from.x} ${from.y} H ${lane - a} Q ${lane} ${from.y} ${lane} ${from.y + down}
    V ${to.y - down} Q ${lane} ${to.y} ${lane + b} ${to.y} H ${to.x}`;
}

function placeGroups(zones: ReturnType<typeof mapLayout>["zones"], width: number, expanded: ReadonlySet<string>, selected: string) {
  const columns = width < 570 || zones.length < 2 ? 1 : 2;
  const gutter = columns === 1 ? 40 : Math.min(142, Math.max(76, width * .15));
  const cardWidth = Math.min(350, columns === 1 ? width - 64 : (width - 56 - gutter) / 2);
  const left = (width - columns * cardWidth - (columns - 1) * gutter) / 2;
  const anchors = new Map<string, Anchor>();
  let y = 24;
  let rowBottom = y;
  const cards = zones.map((zone, index) => {
    const column = index % columns;
    if (index && !column) y = rowBottom + 26;
    const x = left + column * (cardWidth + gutter);
    const nodes = expanded.has(zone.name) ? zone.nodes : zone.nodes.filter((node, i) => i < previewRows || node.id === selected);
    const height = headerHeight + nodes.length * rowHeight + (zone.nodes.length > previewRows ? moreHeight : 0);
    const side = column === 0 ? 1 : -1;
    nodes.forEach((node, i) => anchors.set(node.id, {
      x: column === 0 ? x + cardWidth : x, y: y + headerHeight + (i + .5) * rowHeight, side,
    }));
    rowBottom = Math.max(rowBottom, y + height);
    return { ...zone, shown: nodes, x, y, width: cardWidth, height, side };
  });
  return { cards, anchors, height: rowBottom + 24 };
}

const glyphPaths = {
  directory: "M2 5h5l2 2h11v11H2z",
  file: "M5 2h8l5 5v13H5z M13 2v6h5",
  definition: "m7 6-5 5 5 5m8-10 5 5-5 5m-2-13-4 20",
  test: "M8 3h6m-5 0v6l-6 10q0 1 2 1h12q2 0 2-1L13 9V3M7 14h8",
  route: "M3 6h10a4 4 0 0 1 0 8H7m3-3-3 3 3 3",
  map: "M3 3h6v6H3z M14 14h6v6h-6z M3 14h6v6H3z M6 9v5m0-3h11v3",
  neighbors: "M2 9h5v5H2z M16 2h5v5h-5z M16 16h5v5h-5z M7 11h4V5h5m-5 6v7h5",
};

function Glyph({ kind }: { kind: keyof typeof glyphPaths }) {
  return <svg aria-hidden="true" width="16" height="16" viewBox="0 0 23 23" fill="none"
    stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><path d={glyphPaths[kind]} /></svg>;
}

export function GraphMap({ graph, selected, onSelect }: {
  graph: GraphSnapshot;
  selected: string;
  onSelect: (node: GraphNode) => void;
}) {
  const [focused, setFocused] = useState(false);
  const [zoom, setZoom] = useState(100);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [width, setWidth] = useState(700);
  const view = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!view.current) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(100, entry.contentRect.width)));
    observer.observe(view.current);
    return () => observer.disconnect();
  }, []);
  const overview = useMemo(() => mapLayout(graph), [graph]);
  const selectionOutside = !overview.points.some(node => node.id === selected);
  const showNeighbors = focused || selectionOutside;
  const layout = useMemo(() => showNeighbors ? mapLayout(graph, selected) : overview, [graph, overview, selected, showNeighbors]);
  const { cards, anchors, height } = placeGroups(layout.zones, width, expanded, selected);
  const neighbors = new Set<string>();
  const linked = new Set<string>();
  const edges = layout.links.flatMap(({ from, to, heuristic }, index) => {
    const start = anchors.get(from);
    const end = anchors.get(to);
    if (!start || !end) return [];
    linked.add(from);
    linked.add(to);
    if (from === selected) neighbors.add(to);
    if (to === selected) neighbors.add(from);
    return [{ id: from + to, d: wire(start, end, index % 5), heuristic, active: from === selected || to === selected }];
  }).sort((a, b) => Number(a.active) - Number(b.active));

  function changeZoom(next: number) {
    setZoom(next);
    if (next === 100) view.current?.scrollTo(0, 0);
  }

  return <section className="kg-map kg-panel" aria-label="Repository map">
    <div className="kg-map-head">
      <div className="kg-map-title"><span className="kg-map-icon"><Glyph kind="map" /></span>
        <div><h2>Repository map</h2><p>{anchors.size} of {graph.nodes.length} nodes · {edges.length} connections shown</p></div>
      </div>
      <div className="kg-map-actions">
        <button type="button" aria-pressed={showNeighbors} onClick={() => {
          if (selectionOutside && overview.points[0]) onSelect(overview.points[0]);
          setFocused(!showNeighbors);
          view.current?.scrollTo(0, 0);
        }}><Glyph kind="neighbors" />Neighbors</button>
        <div className="kg-map-zoom">
          <button type="button" aria-label="Zoom out" disabled={zoom === 100} onClick={() => changeZoom(zoom - 25)}>−</button>
          <button type="button" aria-label="Reset graph zoom" onClick={() => changeZoom(100)}>{zoom}%</button>
          <button type="button" aria-label="Zoom in" disabled={zoom === 200} onClick={() => changeZoom(zoom + 25)}>+</button>
        </div>
      </div>
    </div>
    <div className="kg-map-viewport" ref={view} tabIndex={0} role="region" aria-label="Scrollable repository diagram">
      <div className="kg-map-stage" style={{ width, height, zoom: zoom / 100 }}>
        <svg className="kg-map-lines" aria-hidden="true" width={width} height={height}>
          {edges.map(edge => <path key={edge.id} d={edge.d} data-active={edge.active}
            strokeDasharray={edge.heuristic ? "4 4" : undefined} />)}
        </svg>
        {cards.map(card => {
          const parts = card.name.split("/");
          const short = parts.pop();
          const color = overview.zones.findIndex(zone => zone.name === card.name);
          return <div className="kg-map-group" key={card.name} data-side={card.side}
            style={{ left: card.x, top: card.y, width: card.width, height: card.height,
              "--map-directory": `var(--map-color-${Math.max(0, color)})` } as CSSProperties}>
            <div className="kg-map-group-head" style={{ height: headerHeight }}>
              <span className="kg-map-folder"><Glyph kind="directory" /></span>
              <div title={card.name}><strong>{short}</strong>{parts.length > 0 && <small>{parts.join("/")}/</small>}</div>
            </div>
            {card.shown.map(node => <button key={node.id} type="button" className="kg-map-node"
              data-linked={linked.has(node.id)} data-emphasis={node.id === selected ? "selected" : neighbors.has(node.id) ? "neighbor" : "normal"}
              aria-label={`${node.name} · ${node.path}`} aria-pressed={node.id === selected}
              title={`${node.name} · ${node.path}`} onClick={() => onSelect(node)} style={{ height: rowHeight }}>
              <Glyph kind={node.kind} /><span>{node.kind === "file" ? node.name.split("/").at(-1) : node.name}</span>
            </button>)}
            {card.nodes.length > previewRows && <button type="button" className="kg-map-more" style={{ height: moreHeight }}
              aria-expanded={expanded.has(card.name)} aria-label={`${expanded.has(card.name) ? "Collapse" : "Expand"} ${card.name}`}
              onClick={() => setExpanded(previous => {
                const next = new Set(previous);
                if (next.has(card.name)) next.delete(card.name); else next.add(card.name);
                return next;
              })}>{expanded.has(card.name) ? "Show fewer" : `Show all ${card.nodes.length} mapped nodes`}</button>}
          </div>;
        })}
      </div>
    </div>
    <div className="kg-map-footer">
      <span>{cards.length} {cards.length === 1 ? "directory" : "directories"} shown</span>
      <ul className="kg-map-key" aria-label="Connection styles">
        <li>Resolved</li><li data-resolution="heuristic">Heuristic</li>
      </ul>
    </div>
  </section>;
}
