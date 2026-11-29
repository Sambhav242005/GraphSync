"use client";

import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import type { GraphNode, GraphSnapshot } from "@/lib/workspace";

const overviewLimit = 72;
const focusedLimit = 32;
const centers = [[26, 24], [57, 23], [78, 40], [67, 70], [36, 75], [20, 56], [48, 49]];
const smallMaps = [[], [[50, 50]], [[30, 45], [70, 56]], [[30, 33], [70, 38], [49, 69]],
  [[28, 28], [68, 27], [72, 67], [30, 69]]];
const goldenAngle = Math.PI * (3 - Math.sqrt(5));

type Point = { node: GraphNode; x: number; y: number; color: number; radius: number; hub: boolean };

function directory(path: string) {
  const segments = path.split("/");
  const depth = segments[1] === "app" || segments[1] === "src" ? 3 : 2;
  return segments.slice(0, Math.min(depth, segments.length - 1)).join("/") || "Root files";
}

function mapLayout(graph: GraphSnapshot, focus?: string) {
  const related = new Set<string>();
  const degrees = new Map<string, number>();
  const connected = new Map<string, Set<string>>();
  for (const edge of graph.edges) {
    if (!edge.target_id || edge.target_id === edge.source_id) continue;
    for (const [id, neighbor] of [[edge.source_id, edge.target_id], [edge.target_id, edge.source_id]]) {
      degrees.set(id, (degrees.get(id) ?? 0) + 1);
      const neighbors = connected.get(id) ?? new Set<string>();
      neighbors.add(neighbor);
      connected.set(id, neighbors);
    }
    if (edge.source_id === focus) related.add(edge.target_id);
    if (edge.target_id === focus) related.add(edge.source_id);
  }

  const groups = new Map<string, GraphNode[]>();
  for (const node of graph.nodes) {
    if (focus && node.id !== focus && !related.has(node.id)) continue;
    const key = directory(node.path);
    const group = groups.get(key) ?? [];
    group.push(node);
    groups.set(key, group);
  }
  const order = (a: GraphNode, b: GraphNode) => Number(b.id === focus) - Number(a.id === focus) ||
    (degrees.get(b.id) ?? 0) - (degrees.get(a.id) ?? 0) || a.path.localeCompare(b.path) || a.name.localeCompare(b.name);
  const ranked = [...groups].sort(([a, left], [b, right]) => right.length - left.length || a.localeCompare(b));
  const lanes = ranked.slice(0, centers.length);
  const excluded = new Set(ranked.slice(centers.length).flatMap(([, nodes]) => nodes.map(node => node.id)));
  if (focus && excluded.has(focus)) {
    const containing = ranked.find(([, nodes]) => nodes.some(node => node.id === focus));
    if (containing) lanes[lanes.length - 1] = containing;
  }
  const limit = focus ? focusedLimit : overviewLimit;
  const take = Math.floor(limit / Math.max(1, lanes.length));
  const points = lanes.flatMap(([, all], color) => {
    const candidates = [...all].sort(order);
    const nodes: GraphNode[] = [];
    const neighbors = new Set<string>();
    while (nodes.length < take && candidates.length) {
      const next = Math.max(0, candidates.findIndex(node => neighbors.has(node.id)));
      const [node] = candidates.splice(next, 1);
      nodes.push(node);
      for (const relatedId of connected.get(node.id) ?? []) neighbors.add(relatedId);
    }
    const [centerX, centerY] = (smallMaps[lanes.length] ?? centers)[color];
    const spread = lanes.length === 1 ? Math.min(28, 6 + nodes.length * 1.2) : lanes.length <= 4 ? 18 : 13;
    return nodes.map((node, index): Point => {
      const angle = color * .8 + index * goldenAngle;
      const distance = index ? (focus && lanes.length === 1 ? 7 : 3.8) + Math.sqrt(index / nodes.length) * spread : 0;
      const degree = degrees.get(node.id) ?? 0;
      return { node, color, x: centerX + Math.cos(angle) * distance, y: centerY + Math.sin(angle) * distance,
        radius: index === 0 ? Math.min(19, 11 + Math.sqrt(degree)) : Math.min(8, 3.5 + Math.sqrt(degree)), hub: index === 0 };
    });
  });
  const visible = new Map(points.map(point => [point.node.id, point]));
  const links = graph.edges.flatMap(edge => {
    const from = visible.get(edge.source_id);
    const to = edge.target_id ? visible.get(edge.target_id) : undefined;
    return from && to && from !== to ? [{ from, to, heuristic: edge.resolution === "heuristic" }] : [];
  });
  return { points, links, labels: lanes.map(([name]) => name) };
}

export function primaryGraphNode(graph: GraphSnapshot) {
  const layout = mapLayout(graph);
  return layout.points.find(({ node }) => node.kind === "definition")?.node ?? layout.points[0]?.node ?? graph.nodes[0];
}

export function GraphMap({ graph, selected, onSelect }: {
  graph: GraphSnapshot;
  selected: string;
  onSelect: (node: GraphNode) => void;
}) {
  const [focused, setFocused] = useState(false);
  const [zoom, setZoom] = useState(100);
  const canvas = useRef<HTMLCanvasElement>(null);
  const view = useRef<HTMLDivElement>(null);
  const overview = useMemo(() => mapLayout(graph), [graph]);
  const selectionOutside = !overview.points.some(point => point.node.id === selected);
  const showNeighbors = focused || selectionOutside;
  const layout = useMemo(() => showNeighbors ? mapLayout(graph, selected) : overview,
    [graph, overview, selected, showNeighbors]);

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
      const colors = layout.labels.map((_, index) => palette.getPropertyValue(`--map-color-${index}`).trim());
      const drawEdge = ({ from, to, heuristic }: typeof layout.links[number], active: boolean) => {
        const x = from.x * width / 100;
        const y = from.y * height / 100;
        const endX = to.x * width / 100;
        const endY = to.y * height / 100;
        const bend = .19;
        context.beginPath();
        context.moveTo(x, y);
        context.bezierCurveTo(x + (endY - y) * bend, y - (endX - x) * bend,
          endX + (endY - y) * bend, endY - (endX - x) * bend, endX, endY);
        context.strokeStyle = colors[from.color];
        context.globalAlpha = active ? .86 : heuristic ? .25 : .46;
        context.lineWidth = active ? 1.65 : 1;
        context.setLineDash(heuristic ? [3, 4] : []);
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
  }, [layout, selected]);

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
      <div className="kg-map-stage" style={{ "--map-zoom": `${zoom}%` } as CSSProperties}>
        <canvas ref={canvas} className="kg-map-lines" aria-hidden="true" />
        {layout.points.map(point => (
          <button key={point.node.id} type="button" className="kg-map-node" data-hub={point.hub}
            data-label-side={point.x > 63 ? "left" : "right"} aria-label={`${point.node.name} · ${point.node.path}`}
            title={point.node.name} aria-pressed={point.node.id === selected} onClick={() => onSelect(point.node)}
            style={{ "--map-node-x": `${point.x}%`, "--map-node-y": `${point.y}%`,
              "--map-node-size": `${point.radius * 2}px`, "--map-node-color": `var(--map-color-${point.color})` } as CSSProperties}>
            <span className="kg-map-dot" />
            {(point.hub || point.node.id === selected) && <span className="kg-map-label" aria-hidden="true">{
              point.node.kind === "file" ? point.node.name.split("/").at(-1) : point.node.name
            }</span>}
          </button>
        ))}
      </div>
    </div>
    <ul className="kg-map-legend" aria-label="Directory colors">
      {layout.labels.map((label, index) => <li key={label} style={{ "--map-node-color": `var(--map-color-${index})` } as CSSProperties}>{label}</li>)}
    </ul>
  </section>;
}
