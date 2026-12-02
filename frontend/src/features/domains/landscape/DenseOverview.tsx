import { useComputedColorScheme } from "@mantine/core";
import { useReactFlow, useViewport, type XYPosition } from "@xyflow/react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";

import type { Asset, Domain, Edge, LandscapeCopy } from "./types";
import type { LandscapeLayout } from "./layout";
import { relationLanes } from "./relationLanes";
import { overviewRadius } from "./glyphSize";
import { domainColors } from "./domainColors";
import styles from "./DenseOverview.module.css";

type Props = {
  layout: LandscapeLayout;
  copy: LandscapeCopy;
  domains: Domain[];
  assets: Asset[];
  edges: Edge[];
  active: boolean;
  selectedEdge: Edge | null;
  onSelect: (id: string | null) => void;
  onSelectEdge: (edge: Edge) => void;
  onOpenDomain: (id: string) => void;
  onOpenUncategorized: () => void;
};
type Dot = XYPosition & { asset: Asset; radius: number };
type Wire = { relation: Edge; from: Dot; to: Dot; route: XYPosition[]; bounds: Box };
type Hit = Dot | Wire;
type Box = { x: number; y: number; width: number; height: number };

function segmentDistance(point: XYPosition, from: XYPosition, to: XYPosition) {
  const dx = to.x - from.x, dy = to.y - from.y;
  const length = dx * dx + dy * dy;
  const t = length ? Math.max(0, Math.min(1, ((point.x - from.x) * dx + (point.y - from.y) * dy) / length)) : 0;
  return Math.hypot(point.x - from.x - dx * t, point.y - from.y - dy * t);
}

// Most pairs have one straight segment. Distinct relations with the same ends
// share the focus view's lane ordering and remain individually selectable.
function routeWire(relation: Edge, from: Dot, to: Dot, lane: number): Wire {
  let route: XYPosition[] = [from, to];
  const dx = to.x - from.x, dy = to.y - from.y;
  const length = Math.hypot(dx, dy);
  if (!length) {
    const r = from.radius + 9 + Math.abs(lane) * 12;
    const side = lane < 0 ? -1 : 1;
    route = Array.from({ length: 21 }, (_, i) => {
      const angle = Math.PI * (0.5 + 2 * i / 20);
      return { x: from.x + r * Math.cos(angle), y: from.y + side * r * (Math.sin(angle) - 1) };
    });
  } else if (lane) {
    const bend = lane * Math.min(38, length * 0.55);
    route = Array.from({ length: 11 }, (_, i) => {
      const t = i / 10, offset = 4 * t * (1 - t) * bend / length;
      return { x: from.x + dx * t - dy * offset, y: from.y + dy * t + dx * offset };
    });
  }
  const xs = route.map(p => p.x), ys = route.map(p => p.y);
  const x = Math.min(...xs), y = Math.min(...ys);
  return { relation, from, to, route, bounds: { x, y, width: Math.max(...xs) - x, height: Math.max(...ys) - y } };
}

function drawWire(ctx: CanvasRenderingContext2D, route: XYPosition[]) {
  ctx.moveTo(route[0].x, route[0].y);
  for (let i = 1; i < route.length; i++) ctx.lineTo(route[i].x, route[i].y);
}

function drawArrow(ctx: CanvasRenderingContext2D, route: XYPosition[], inset: number, head: number) {
  let index = route.length - 2;
  let distance = 0;
  for (; index >= 0; index--) {
    const next = route[index + 1];
    const previous = route[index];
    distance += Math.hypot(next.x - previous.x, next.y - previous.y);
    if (distance >= inset) break;
  }
  if (index < 0) return;
  const from = route[index];
  const to = route[index + 1];
  const length = Math.hypot(to.x - from.x, to.y - from.y);
  if (length < 1e-6) return;
  const ux = (to.x - from.x) / length;
  const uy = (to.y - from.y) / length;
  const along = distance - inset;
  const x = from.x + ux * along;
  const y = from.y + uy * along;
  const wing = head / 2;
  ctx.moveTo(x, y);
  ctx.lineTo(x - ux * head - uy * wing, y - uy * head + ux * wing);
  ctx.lineTo(x - ux * head + uy * wing, y - uy * head - ux * wing);
  ctx.closePath();
}

function marker(ctx: CanvasRenderingContext2D, dot: Dot, radius: number) {
  const { x, y } = dot;
  if (dot.asset.kind === "entity") {
    ctx.moveTo(x + radius, y);
    ctx.arc(x, y, radius, 0, 2 * Math.PI);
  } else {
    ctx.moveTo(x, y - radius);
    ctx.lineTo(x + radius, y);
    ctx.lineTo(x, y + radius);
    ctx.lineTo(x - radius, y);
    ctx.closePath();
  }
}

function overlaps(a: Box, b: Box) {
  return a.x < b.x + b.width && a.x + a.width > b.x && a.y < b.y + b.height && a.y + a.height > b.y;
}

export function DenseOverview({
  layout, domains, assets, edges, copy, onSelect, onSelectEdge, onOpenDomain,
  onOpenUncategorized, active, selectedEdge,
}: Props) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const background = useRef<HTMLCanvasElement | null>(null);
  const domainButtons = useRef(new Map<string | null, HTMLButtonElement>());
  const { x, y, zoom } = useViewport();
  const { setCenter } = useReactFlow();
  const scheme = useComputedColorScheme("light");
  const paints = useMemo(() => {
    const occupied = new Set(layout.regions.map(region => region.id));
    return domainColors(domains.filter(domain => occupied.has(domain.id)), scheme);
  }, [domains, layout, scheme]);
  const [size, setSize] = useState({ width: 0, height: 0 });
  const [hover, setHover] = useState<Hit | null>(null);
  const [keyboard, setKeyboard] = useState(false);
  const pointer = useRef({ x: 0, y: 0, down: false, dragged: false });

  const scene = useMemo(() => {
    const dots = assets.map(asset => ({
      asset, ...layout.points.get(asset.id)!, radius: layout.glyphs.get(asset.id)!.radius,
    }));
    const byId = new Map(dots.map(dot => [dot.asset.id, dot]));
    const connections = new Map<Dot, Wire[]>(dots.map(dot => [dot, []]));
    const byEdge = new Map<Edge, Wire>();
    const lanes = relationLanes(edges);
    for (const relation of edges) {
      const from = byId.get(relation.source)!, to = byId.get(relation.target)!;
      const wire = routeWire(relation, from, to, lanes.get(relation)!);
      byEdge.set(relation, wire);
      connections.get(from)!.push(wire);
      if (from !== to) connections.get(to)!.push(wire);
    }
    const names = new Map(domains.map(domain => [domain.id, domain.name]));
    const regions = layout.regions.map(region => ({
      ...region, path: new Path2D(region.path),
      name: region.id ? names.get(region.id)! : copy.uncategorized,
    }));
    const labelOrder = [...regions].sort((a, b) => a.depth - b.depth || b.count - a.count);
    return { dots, connections, byEdge, wires: [...byEdge.values()], regions, labelOrder };
  }, [domains, assets, edges, layout, copy.uncategorized]);

  const target = active ? hover ?? (selectedEdge ? scene.byEdge.get(selectedEdge) : null) : null;
  const node = target && "asset" in target ? target : null;
  const wire = target && "relation" in target ? target : null;
  const direct = useMemo(() => node ? scene.connections.get(node) ?? [] : wire ? [wire] : [], [node, wire, scene]);
  const neighbors = useMemo(() => {
    const result = new Set<Dot>(node ? [node] : []);
    for (const edge of direct) { result.add(edge.from); result.add(edge.to); }
    return result;
  }, [direct, node]);

  useLayoutEffect(() => {
    const el = canvas.current!;
    const update = () => setSize({ width: el.clientWidth, height: el.clientHeight });
    update();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  // The overview and the selected React Flow objects share world coordinates.
  // Batch subdued marks by kind; only the pointed neighborhood uses screen-size text.
  useLayoutEffect(() => {
    const el = canvas.current;
    if (!el || !size.width || !size.height || !active) return;
    const { width, height } = size;
    const dpr = window.devicePixelRatio || 1;
    if (el.width !== Math.round(width * dpr)) el.width = Math.round(width * dpr);
    if (el.height !== Math.round(height * dpr)) el.height = Math.round(height * dpr);
    const ctx = el.getContext("2d");
    if (!ctx) return;
    const style = getComputedStyle(el);
    const color = (variable: string) => style.getPropertyValue(variable).trim();
    const colors = {
      entity: color("--dense-entity"), channel: color("--dense-channel"), paper: color("--mantine-color-body"),
      line: color("--dense-wire"), ink: color("--dense-ink"), active: color("--dense-active"),
    };
    ctx.setTransform(dpr * zoom, 0, 0, dpr * zoom, dpr * x, dpr * y);
    const left = -x / zoom, top = -y / zoom, right = (width - x) / zoom, bottom = (height - y) / zoom;
    ctx.clearRect(left, top, width / zoom, height / zoom);
    const visible = (box: Box) => box.x <= right && box.y <= bottom &&
      box.x + box.width >= left && box.y + box.height >= top;
    // Composite complete colors first so deeply nested domains neither fade
    // nor accumulate their ancestors' tints. Feather only the finished field.
    const featherRadius = 12;
    const padding = featherRadius * 3;
    const field = background.current ??= document.createElement("canvas");
    const fieldWidth = Math.round((width + padding * 2) * dpr);
    const fieldHeight = Math.round((height + padding * 2) * dpr);
    if (field.width !== fieldWidth) field.width = fieldWidth;
    if (field.height !== fieldHeight) field.height = fieldHeight;
    const fieldContext = field.getContext("2d");
    if (!fieldContext) return;
    fieldContext.setTransform(1, 0, 0, 1, 0, 0);
    fieldContext.clearRect(0, 0, field.width, field.height);
    fieldContext.setTransform(dpr * zoom, 0, 0, dpr * zoom, dpr * (x + padding), dpr * (y + padding));
    for (const region of scene.regions) {
      fieldContext.fillStyle = paints.get(region.id)!;
      fieldContext.fill(region.path);
    }
    ctx.save();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.globalAlpha = 1;
    ctx.filter = `blur(${featherRadius * dpr}px)`;
    ctx.drawImage(field, -padding, -padding, width + padding * 2, height + padding * 2);
    ctx.restore();
    ctx.globalAlpha = target ? 0.18 : 0.45;
    ctx.strokeStyle = colors.line;
    ctx.lineWidth = Math.max(0.8 / zoom, 1.25);
    ctx.beginPath();
    for (const wire of scene.wires) {
      if (visible(wire.bounds)) drawWire(ctx, wire.route);
    }
    ctx.stroke();
    if (zoom >= 0.55) {
      ctx.fillStyle = colors.line;
      ctx.beginPath();
      for (const wire of scene.wires) {
        if (!visible(wire.bounds)) continue;
        if (wire.from !== wire.to && Math.hypot(wire.to.x - wire.from.x, wire.to.y - wire.from.y)
          < wire.from.radius + wire.to.radius + 8 / zoom) continue;
        drawArrow(ctx, wire.route, overviewRadius(wire.to.radius, zoom) / zoom + 1.5, 4 / zoom);
      }
      ctx.fill();
    }
    ctx.globalAlpha = target ? 0.4 : 0.86;
    for (const kind of ["entity", "channel"] as const) {
      ctx.fillStyle = colors[kind];
      ctx.beginPath();
      for (const dot of scene.dots) {
        if (dot.asset.kind !== kind) continue;
        const radius = overviewRadius(dot.radius, zoom) / zoom;
        if (dot.x < left - radius || dot.x > right + radius || dot.y < top - radius || dot.y > bottom + radius) continue;
        marker(ctx, dot, radius);
      }
      ctx.fill();
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.globalAlpha = 1;
    const font = style.fontFamily;
    const screen = (point: XYPosition) => ({ x: point.x * zoom + x, y: point.y * zoom + y });
    const reserved: Box[] = [];

    function caption(label: string, point: XYPosition, fill: string, primary = false) {
      if (!ctx || point.x < 0 || point.y < 0 || point.x > width || point.y > height) return;
      ctx.font = (primary ? "600 12px " : "11px ") + font;
      const w = Math.min(width - 4, ctx.measureText(label).width + 8), h = primary ? 17 : 15;
      const clampX = (value: number) => Math.max(2, Math.min(width - w - 2, value));
      const clampY = (value: number) => Math.max(2, Math.min(height - h - 2, value));
      let best: Box | null = null;
      let bestDistance = Infinity;
      function consider(left: number, top: number) {
        const candidate = { x: clampX(left), y: clampY(top), width: w, height: h };
        const distance = Math.hypot(candidate.x + w / 2 - point.x, candidate.y + h / 2 - point.y);
        if (distance >= bestDistance || reserved.some(box => overlaps(candidate, box))) return;
        best = candidate;
        bestDistance = distance;
      }
      for (const offset of [7, -h - 7, 24, -h - 24]) consider(point.x - w / 2, point.y + offset);
      if (!best) {
        // Dense neighborhoods fan out across free screen space before labels
        // have to share their anchor. Keep the anchor identifiable with a lead.
        for (let cy = 2; cy < height; cy += h + 2) {
          for (let cx = 2; cx < width; cx += 12) consider(cx, cy);
        }
      }
      if (!best) return;
      const chosen = best as Box;
      reserved.push(chosen);
      if (bestDistance > 24) {
        ctx.beginPath();
        ctx.strokeStyle = colors.line;
        ctx.globalAlpha = 0.62;
        ctx.lineWidth = 0.7;
        ctx.moveTo(point.x, point.y);
        ctx.lineTo(Math.max(chosen.x, Math.min(chosen.x + w, point.x)), Math.max(chosen.y, Math.min(chosen.y + h, point.y)));
        ctx.stroke();
      }
      ctx.globalAlpha = 0.95;
      ctx.fillStyle = colors.paper;
      ctx.fillRect(chosen.x, chosen.y, w, h);
      ctx.globalAlpha = 1;
      ctx.fillStyle = fill;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(label, chosen.x + w / 2, chosen.y + h / 2, w - 6);
    }

    ctx.strokeStyle = colors.active;
    ctx.fillStyle = colors.active;
    for (const edge of direct) {
      const route = edge.route.map(screen);
      if (!visible(edge.bounds)) continue;
      ctx.lineWidth = 1.25;
      ctx.beginPath(); drawWire(ctx, route); ctx.stroke();
      ctx.beginPath();
      drawArrow(ctx, route, overviewRadius(edge.to.radius, zoom) * 1.16 + 1, 5);
      ctx.fill();
    }
    for (const dot of neighbors) {
      const pos = screen(dot);
      ctx.beginPath(); marker(ctx, { ...dot, ...pos }, overviewRadius(dot.radius, zoom) * (dot === node ? 1.25 : 1));
      ctx.fillStyle = colors[dot.asset.kind]; ctx.fill();
      ctx.strokeStyle = colors.paper; ctx.lineWidth = 1; ctx.stroke();
    }
    const visibleNeighbors = [...neighbors].filter(dot => visible({ ...dot, width: 0, height: 0 }));
    for (const dot of visibleNeighbors.slice(0, 24)) caption(dot.asset.name, screen(dot), colors.ink, true);
    for (const edge of direct.length > 24 ? [] : direct) {
      const a = screen(edge.route[Math.floor((edge.route.length - 1) / 2)]);
      const b = screen(edge.route[Math.ceil((edge.route.length - 1) / 2)]);
      caption(copy.verb[edge.relation.kind], { x: (a.x+b.x)/2, y: (a.y+b.y)/2 - 10 }, colors.active);
    }

    const shownDomainLabels = new Set<string | null>();
    for (const region of scene.labelOrder) {
      const button = domainButtons.current.get(region.id);
      if (!visible(region.bounds)) continue;
      const parent = region.depth === 0;
      const projected = { width: region.bounds.width * zoom, height: region.bounds.height * zoom };
      if (!parent && (projected.width * projected.height < 12_000 ||
        Math.min(projected.width, projected.height) < 65)) continue;
      const pos = screen(region.label);
      ctx.font = (parent ? "750 17px " : "500 11px ") + font;
      const labelWidth = ctx.measureText(region.name).width;
      if (projected.height < (parent ? 24 : 18)) continue;
      const maxWidth = Math.max(0, Math.min(projected.width - 8, labelWidth));
      if (maxWidth < Math.min(30, labelWidth)) continue;
      const labelHeight = parent ? 22 : 14;
      const box = { x: pos.x - maxWidth / 2, y: pos.y - labelHeight / 2, width: maxWidth, height: labelHeight };
      if (box.x < 2 || box.y < 2 || box.x + box.width > width - 2 || box.y + box.height > height - 2) continue;
      const spacing = { x: box.x - 4, y: box.y - 2, width: box.width + 8, height: box.height + 4 };
      if (reserved.some(b => overlaps(spacing, b))) continue;
      reserved.push(spacing);
      if (button) {
        shownDomainLabels.add(region.id);
        button.hidden = false;
        button.style.left = `${spacing.x}px`;
        button.style.top = `${spacing.y}px`;
        button.style.width = `${spacing.width}px`;
        button.style.height = `${spacing.height}px`;
      }
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.lineJoin = "round";
      ctx.lineWidth = parent ? 6 : 3;
      ctx.strokeStyle = colors.paper;
      ctx.strokeText(region.name, pos.x, pos.y, maxWidth);
      ctx.fillStyle = colors.ink;
      ctx.fillText(region.name, pos.x, pos.y, maxWidth);
    }
    for (const [id, button] of domainButtons.current) {
      button.hidden = !shownDomainLabels.has(id);
    }
    if (!target && zoom >= 0.9) {
      ctx.font = "500 11px " + font;
      ctx.textAlign = "center";
      ctx.textBaseline = "top";
      ctx.lineWidth = 3;
      ctx.strokeStyle = colors.paper;
      ctx.fillStyle = colors.ink;
      for (const dot of scene.dots) {
        const pos = screen(dot);
        if (pos.x < 0 || pos.x > width || pos.y < 0 || pos.y > height) continue;
        const top = pos.y + overviewRadius(dot.radius, zoom) + 4;
        const w = ctx.measureText(dot.asset.name).width + 6;
        const box = { x: pos.x - w / 2, y: top - 2, width: w, height: 16 };
        if (reserved.some(b => overlaps(b, box))) continue;
        reserved.push(box);
        ctx.strokeText(dot.asset.name, pos.x, top);
        ctx.fillText(dot.asset.name, pos.x, top);
      }
    }
  }, [scene, paints, size, x, y, zoom, scheme, active, target, neighbors, direct, copy.verb]);

  useEffect(() => {
    if (!active) { setHover(null); return; }
    const el = canvas.current!;
    const graph = el.closest<HTMLElement>(".react-flow")!;
    const pane = graph.querySelector<HTMLElement>(".react-flow__pane")!;
    let pending = 0;
    function pick(event: MouseEvent | PointerEvent): Hit | null {
      const box = el.getBoundingClientRect();
      const p = { x: (event.clientX - box.left - x) / zoom, y: (event.clientY - box.top - y) / zoom };
      let dotHit: Dot | null = null, best = Infinity;
      for (const dot of scene.dots) {
        const distance = Math.hypot(p.x - dot.x, p.y - dot.y);
        if (distance < best && distance < Math.max(3.2, overviewRadius(dot.radius, zoom) + 2) / zoom) {
          best = distance; dotHit = dot;
        }
      }
      if (dotHit) return dotHit;
      let wireHit: Wire | null = null;
      best = Math.min(100, 2.3 / zoom);
      for (const edge of scene.wires) {
        const bounds = edge.bounds;
        if (p.x < bounds.x - best || p.x > bounds.x + bounds.width + best ||
          p.y < bounds.y - best || p.y > bounds.y + bounds.height + best) continue;
        for (let i = 1; i < edge.route.length; i++) {
          const distance = segmentDistance(p, edge.route[i - 1], edge.route[i]);
          if (distance < best) { best = distance; wireHit = edge; }
        }
      }
      return wireHit;
    }
    function move(event: PointerEvent) {
      const gesture = pointer.current;
      if (gesture.down && Math.hypot(event.clientX - gesture.x, event.clientY - gesture.y) > 4) gesture.dragged = true;
      if (pending) cancelAnimationFrame(pending);
      pending = requestAnimationFrame(() => {
        pending = 0;
        const hit = !event.buttons ? pick(event) : null;
        setHover(hit); setKeyboard(false);
        pane.style.cursor = hit ? "pointer" : "";
      });
    }
    function down(event: PointerEvent) {
      pointer.current = { x: event.clientX, y: event.clientY, down: true, dragged: false };
    }
    function up() { pointer.current.down = false; }
    function leave() { cancelAnimationFrame(pending); setHover(null); pane.style.cursor = ""; }
    function click(event: MouseEvent) {
      if (pointer.current.dragged || event.button !== 0) return;
      event.stopPropagation();
      const hit = pick(event);
      if (hit && "asset" in hit) onSelect(hit.asset.id);
      else if (hit) onSelectEdge(hit.relation);
      else onSelect(null);
    }
    pane.addEventListener("pointerdown", down);
    pane.addEventListener("pointermove", move);
    pane.addEventListener("pointerup", up);
    pane.addEventListener("pointerleave", leave);
    pane.addEventListener("click", click, true);
    return () => {
      cancelAnimationFrame(pending); pane.style.cursor = "";
      pane.removeEventListener("pointerdown", down);
      pane.removeEventListener("pointermove", move);
      pane.removeEventListener("pointerup", up);
      pane.removeEventListener("pointerleave", leave);
      pane.removeEventListener("click", click, true);
    };
  }, [active, scene, x, y, zoom, onSelect, onSelectEdge]);

  function keyDown(event: KeyboardEvent<HTMLCanvasElement>) {
    if (!active || !scene.dots.length) return;
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      if (node) onSelect(node.asset.id);
      else if (wire) onSelectEdge(wire.relation);
      return;
    }
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const index = node ? scene.dots.indexOf(node) : -1;
    const step = event.key === "ArrowLeft" ? -1 : 1;
    const dot = scene.dots[(index + step + scene.dots.length) % scene.dots.length];
    setHover(dot); setKeyboard(true);
    const sx = dot.x * zoom + x, sy = dot.y * zoom + y;
    if (sx < 20 || sy < 20 || sx > size.width - 20 || sy > size.height - 20) {
      void setCenter(dot.x, dot.y, { zoom });
    }
  }

  const description = node ? node.asset.name : wire
    ? [wire.from.asset.name, copy.verb[wire.relation.kind], wire.to.asset.name].join(" ") : "";
  return (
    <>
      <canvas ref={canvas} className={styles.canvas} data-dense-overview="" data-active={active}
        data-active-node={node?.asset.id} data-active-edge={wire?.relation.id}
        data-node-count={scene.dots.length} data-edge-count={scene.wires.length}
        role="group" tabIndex={active ? 0 : -1} aria-hidden={!active} aria-label={copy.graphTitle}
        aria-description={copy.denseKeys}
        onFocus={() => { if (active) setKeyboard(true); }}
        onBlur={() => { setKeyboard(false); setHover(null); }} onKeyDown={keyDown} />
      <div className={styles.domainLabels} hidden={!active}>
        {scene.labelOrder.map(region => (
          <button
            key={region.id ?? "uncategorized"}
            ref={button => {
              if (button) domainButtons.current.set(region.id, button);
              else domainButtons.current.delete(region.id);
            }}
            className={styles.domainLabel}
            type="button"
            aria-label={region.name}
            title={region.name}
            hidden
            onClick={() => region.id === null ? onOpenUncategorized() : onOpenDomain(region.id)}
          />
        ))}
      </div>
      <span className={styles.a11y} aria-live="polite">{active && keyboard ? description : ""}</span>
    </>
  );
}
