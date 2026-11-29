"use client";

import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import type { GraphNode, GraphSnapshot } from "@/lib/workspace";

const overviewLimit = 72;
const focusedLimit = 32;
const directoryLimit = 7;
const goldenAngle = Math.PI * (3 - Math.sqrt(5));

type Point = { node: GraphNode; x: number; y: number; color: number; radius: number; hub: boolean };

function directory(path: string) {
  const segments = path.split("/");
  const depth = segments[1] === "app" || segments[1] === "src" ? 3 : 2;
  return segments.slice(0, Math.min(depth, segments.length - 1)).join("/") || "Root files";
}

function groupRows(count: number, compact: boolean) {
  if (!count) return [];
  if (compact || count === 4) return Array.from({ length: Math.ceil(count / 2) }, (_, row) => Math.min(2, count - row * 2));
  if (count <= 3) return [count];
  if (count <= 6) return [3, count - 3];
  return [2, 3, 2];
}

function mapLayout(graph: GraphSnapshot, focus?: string, compact = false, overviewColors?: ReadonlyMap<string, number>) {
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
  const rows = groupRows(lanes.length, compact);
  const slots = rows.flatMap((columns, row) => Array.from({ length: columns }, (_, column) => ({
    x: 100 * (column + .5) / columns, y: 100 * (row + .5) / rows.length,
    width: Math.min(70, 100 / columns - 3), height: 88 / rows.length,
  })));
  const names = lanes.map(([name]) => name.split("/").at(-1) ?? name);
  const reserved = new Set(lanes.map(([name]) => overviewColors?.get(name)));
  const available = Array.from({ length: directoryLimit }, (_, color) => color).filter(color => !reserved.has(color));
  const candidates = lanes.map(([, all]) => [...all].sort(order));
  const hubNeighbors = new Set(candidates.flatMap(([hub]) => [...(connected.get(hub.id) ?? [])]));
  const zones = lanes.map(([name], slot) => {
    const color = overviewColors?.get(name) ?? available.shift()!;
    const [hub, ...remaining] = candidates[slot];
    const nodes = [hub];
    const neighbors = new Set(connected.get(hub.id));
    while (nodes.length < take && remaining.length) {
      const next = Math.max(0, remaining.findIndex(node => neighbors.has(node.id) || hubNeighbors.has(node.id)));
      const [node] = remaining.splice(next, 1);
      nodes.push(node);
      for (const relatedId of connected.get(node.id) ?? []) neighbors.add(relatedId);
    }
    const zone = slots[slot];
    const points = nodes.map((node, index): Point => {
      const angle = color * .74 + index * goldenAngle;
      const distance = index ? Math.sqrt((index + 1) / nodes.length) : 0;
      const neighbors = degree(node.id);
      return { node, color,
        x: zone.x + Math.cos(angle) * distance * zone.width * .39,
        y: zone.y + (Math.sin(angle) * distance * .32 + .06) * zone.height,
        radius: index === 0 ? Math.min(15, 8 + Math.sqrt(neighbors)) : Math.min(7, 3.5 + Math.sqrt(neighbors)), hub: index === 0 };
    });
    const short = names[slot];
    const label = names.indexOf(short) === names.lastIndexOf(short) ? short : name;
    return { ...zone, color, name, label, points };
  });
  const points = zones.flatMap(zone => zone.points);
  const visible = new Map(points.map(point => [point.node.id, point]));
  const paths = new Map<string, { from: Point; to: Point; heuristic: boolean }>();
  for (const edge of graph.edges) {
    const from = visible.get(edge.source_id);
    const to = edge.target_id ? visible.get(edge.target_id) : undefined;
    if (!from || !to || from === to) continue;
    const key = [from.node.id, to.node.id].sort().join(":");
    const heuristic = edge.resolution === "heuristic";
    const existing = paths.get(key);
    if (!existing || (existing.heuristic && !heuristic)) paths.set(key, { from, to, heuristic });
  }
  return { points, links: [...paths.values()], rows: rows.length, zones };
}

export function primaryGraphNode(graph: GraphSnapshot) {
  const { points, links } = mapLayout(graph);
  const degree = new Map<string, number>();
  for (const { from, to } of links) {
    for (const { node } of [from, to]) degree.set(node.id, (degree.get(node.id) ?? 0) + 1);
  }
  const ranked = points.map(({ node }) => node).sort((a, b) => (degree.get(b.id) ?? 0) - (degree.get(a.id) ?? 0));
  return ranked.find(node => node.kind === "definition" && degree.has(node.id)) ?? ranked[0] ?? graph.nodes[0];
}

export function GraphMap({ graph, selected, onSelect }: {
  graph: GraphSnapshot;
  selected: string;
  onSelect: (node: GraphNode) => void;
}) {
  const [focused, setFocused] = useState(false);
  const [zoom, setZoom] = useState(100);
  const [compact, setCompact] = useState(false);
  const canvas = useRef<HTMLCanvasElement>(null);
  const view = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!view.current) return;
    const observer = new ResizeObserver(([entry]) => setCompact(entry.contentRect.width < 550));
    observer.observe(view.current);
    return () => observer.disconnect();
  }, []);
  const overview = useMemo(() => mapLayout(graph, undefined, compact), [graph, compact]);
  const overviewColors = useMemo(() => new Map(overview.zones.map(({ name, color }) => [name, color])), [overview.zones]);
  const selectionOutside = !overview.points.some(point => point.node.id === selected);
  const showNeighbors = focused || selectionOutside;
  const layout = useMemo(() => showNeighbors ? mapLayout(graph, selected, compact, overviewColors) : overview,
    [graph, overview, overviewColors, selected, compact, showNeighbors]);
  const neighbors = useMemo(() => new Set(layout.links.flatMap(({ from, to }) => {
    if (from.node.id === selected) return [to.node.id];
    if (to.node.id === selected) return [from.node.id];
    return [];
  })), [layout.links, selected]);

  useEffect(() => {
    const surface = canvas.current;
    const context = surface?.getContext("2d");
    if (!surface || !context) return;
    function paint() {
      if (!surface || !context) return;
      const width = surface.clientWidth;
      const height = surface.clientHeight;
      if (!width || !height) return;
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      surface.width = Math.ceil(width * ratio);
      surface.height = Math.ceil(height * ratio);
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      const palette = getComputedStyle(surface);
      const colors = Array.from({ length: directoryLimit }, (_, color) => palette.getPropertyValue(`--map-color-${color}`).trim());
      context.lineCap = "round";
      const drawEdge = ({ from, to, heuristic }: typeof layout.links[number], active: boolean) => {
        const x = from.x * width / 100;
        const y = from.y * height / 100;
        const endX = to.x * width / 100;
        const endY = to.y * height / 100;
        const betweenGroups = from.color !== to.color;
        const bend = betweenGroups ? .11 : .2;
        context.beginPath();
        context.moveTo(x, y);
        context.bezierCurveTo(x + (endY - y) * bend, y - (endX - x) * bend,
          endX + (endY - y) * bend, endY - (endX - x) * bend, endX, endY);
        context.strokeStyle = colors[active && to.node.id === selected ? to.color : from.color];
        context.globalAlpha = active ? (heuristic ? .74 : .94) : neighbors.size ? .30 : .44;
        context.lineWidth = active ? 2.15 : betweenGroups ? 1 : .85;
        context.setLineDash(heuristic ? [2.5, 4] : []);
        context.stroke();
      };
      for (const active of [false, true]) {
        for (const edge of layout.links) {
          if ((edge.from.node.id === selected || edge.to.node.id === selected) === active) drawEdge(edge, active);
        }
      }
    }
    const resize = new ResizeObserver(paint);
    resize.observe(surface);
    const theme = new MutationObserver(paint);
    theme.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    paint();
    return () => { resize.disconnect(); theme.disconnect(); };
  }, [layout, neighbors, selected]);

  function changeZoom(next: number) {
    setZoom(next);
    if (next === 100) view.current?.scrollTo(0, 0);
  }

  return <section className="kg-map kg-panel" aria-label="Repository map">
    <div className="kg-map-head">
      <div><h2>Repository map</h2><p>{layout.points.length} of {graph.nodes.length} nodes · {layout.links.length} connections shown</p></div>
      <div className="kg-map-actions">
        <button type="button" aria-pressed={showNeighbors} onClick={() => {
          if (selectionOutside && overview.points[0]) onSelect(overview.points[0].node);
          setFocused(!showNeighbors);
        }}>Neighbors</button>
        <button type="button" aria-label="Zoom out" disabled={zoom === 100} onClick={() => changeZoom(zoom - 25)}>−</button>
        <button type="button" aria-label="Reset graph zoom" onClick={() => changeZoom(100)}>{zoom}%</button>
        <button type="button" aria-label="Zoom in" disabled={zoom === 200} onClick={() => changeZoom(zoom + 25)}>+</button>
      </div>
    </div>
    <div className="kg-map-viewport" ref={view}>
      <div className="kg-map-stage" data-compact={compact}
        style={{ "--map-zoom": `${zoom}%`, "--map-rows": layout.rows } as CSSProperties}>
        {layout.zones.map(zone => <div key={zone.name} className="kg-map-group" aria-hidden="true"
          style={{ "--map-group-x": `${zone.x}%`, "--map-group-y": `${zone.y}%`,
            "--map-group-w": `${zone.width}%`, "--map-group-h": `${zone.height}%`,
            "--map-node-color": `var(--map-color-${zone.color})` } as CSSProperties}>
          <span className="kg-map-group-label">{zone.label}</span>
        </div>)}
        <canvas ref={canvas} className="kg-map-lines" aria-hidden="true" />
        {layout.points.map(point => (
          <button key={point.node.id} type="button" className="kg-map-node" data-hub={point.hub}
            data-emphasis={point.node.id === selected ? "selected" : neighbors.has(point.node.id) ? "neighbor" : neighbors.size ? "context" : "normal"}
            data-label-side={point.x > 57 ? "left" : "right"} aria-label={`${point.node.name} · ${point.node.path}`}
            title={point.node.name} aria-pressed={point.node.id === selected} onClick={() => onSelect(point.node)}
            style={{ "--map-node-x": `${point.x}%`, "--map-node-y": `${point.y}%`,
              "--map-node-size": `${point.radius * 2}px`, "--map-node-color": `var(--map-color-${point.color})` } as CSSProperties}>
            <span className="kg-map-dot" />
            <span className="kg-map-label" aria-hidden="true">{
              point.node.kind === "file" ? point.node.name.split("/").at(-1) : point.node.name
            }</span>
          </button>
        ))}
      </div>
    </div>
    <div className="kg-map-footer">
      <ul className="kg-map-legend" aria-label="Directory colors">
        {layout.zones.map(({ name, color }) => <li key={name} style={{ "--map-node-color": `var(--map-color-${color})` } as CSSProperties}>{name}</li>)}
      </ul>
      {layout.links.length > 0 && <ul className="kg-map-key" aria-label="Connection styles">
        <li>Resolved</li><li data-resolution="heuristic">Heuristic</li>
      </ul>}
    </div>
  </section>;
}
