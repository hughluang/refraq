import { useLayoutEffect, useMemo, useRef, useState } from "react";
import type { XYPosition } from "@xyflow/react";

import type { Edge } from "./types";

type Pose = XYPosition & { opacity: number };
type Scene = { points: Map<string, Pose>; edges: Map<Edge, number> };

export function smoothStep(value: number) {
  const t = Math.max(0, Math.min(1, value));
  return t * t * (3 - 2 * t);
}

// Keep one sampled pose for each glyph and use it to draw both ends of its edges.
// An interrupted transition starts from this frame, including partial fades.
export function useLandscapeScene(
  positions: Map<string, XYPosition>, edges: Edge[], overview: Map<string, XYPosition>,
  centerId: string | null, duration: number,
) {
  const target = useMemo<Scene>(() => ({
    points: new Map(Array.from(positions, ([id, point]) => [id, { ...point, opacity: 1 }])),
    edges: new Map(edges.map(edge => [edge, 1])),
  }), [positions, edges]);
  const [drawn, setDrawn] = useState(target);
  const current = useRef(drawn);
  const lastOverview = useRef(overview);
  useLayoutEffect(() => {
    const from = current.current;
    const snap = lastOverview.current !== overview || !duration;
    lastOverview.current = overview;
    const publish = (next: Scene) => {
      current.current = next;
      setDrawn(next);
    };
    if (from === target || snap) {
      publish(target);
      return;
    }
    const ids = new Set([...from.points.keys(), ...target.points.keys()]);
    const relations = new Set([...from.edges.keys(), ...target.edges.keys()]);
    const origin = centerId ? from.points.get(centerId) ?? overview.get(centerId) : undefined;
    let frame: number;
    const started = performance.now();
    const tick = (now: number) => {
      const elapsed = (now - started) / duration;
      if (elapsed >= 1) {
        publish(target);
        return;
      }
      const move = smoothStep((elapsed - 0.08) / 0.92);
      const enter = smoothStep((elapsed - 0.12) / 0.55);
      const leave = smoothStep(elapsed / 0.53);
      const next: Scene = { points: new Map(), edges: new Map() };
      for (const id of ids) {
        const at = from.points.get(id);
        const dest = target.points.get(id);
        const fromAlpha = at?.opacity ?? 0;
        const opacity = dest ? fromAlpha + (1 - fromAlpha) * enter : fromAlpha * (1 - leave);
        if (!dest && opacity === 0) continue;
        const start = at ?? origin ?? overview.get(id)!;
        const end = dest ?? start;
        next.points.set(id, {
          x: start.x + (end.x - start.x) * move,
          y: start.y + (end.y - start.y) * move,
          opacity,
        });
      }
      for (const edge of relations) {
        const source = next.points.get(edge.source);
        const end = next.points.get(edge.target);
        if (!source || !end) continue;
        const before = from.edges.get(edge) ?? 0;
        const visible = target.edges.has(edge);
        const alpha = visible ? before + (1 - before) * enter : before * (1 - leave);
        if (visible || alpha > 0) next.edges.set(edge, Math.min(alpha, source.opacity, end.opacity));
      }
      publish(next);
      frame = requestAnimationFrame(tick);
    };
    tick(started);
    return () => cancelAnimationFrame(frame);
  }, [target, overview, centerId, duration]);
  return drawn;
}
