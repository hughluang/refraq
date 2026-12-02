import type { Edge } from "./types";

type Point = { x: number; y: number };

export function layoutPerspective(
  centerId: string,
  points: Map<string, Point>,
  edges: Edge[],
  size: { width: number; height: number },
  zoom: number,
  clearance: { x: number; y: number; spacing: number },
) {
  const center = points.get(centerId)!;
  const positions = new Map<string, Point>();
  positions.set(centerId, center);

  const neighbors = new Set<string>();
  for (const edge of edges) {
    if (edge.source === centerId) neighbors.add(edge.target);
    if (edge.target === centerId) neighbors.add(edge.source);
  }
  neighbors.delete(centerId);
  const bearings = [...neighbors].map(id => {
    const point = points.get(id)!;
    return { id, angle: Math.atan2(point.y - center.y, point.x - center.x) };
  }).sort((a, b) => a.angle - b.angle || a.id.localeCompare(b.id));

  // A small opening in the circle keeps a chord between opposite neighbors
  // clear of the center. Choose the rotation that best preserves bearings.
  const count = bearings.length;
  const step = 2 * Math.PI / Math.max(1, count + (count % 2 === 0 ? 0.6 : 0));
  let cos = 0;
  let sin = 0;
  bearings.forEach(({ angle }, index) => {
    cos += Math.cos(angle - index * step);
    sin += Math.sin(angle - index * step);
  });
  const rotation = Math.atan2(sin, cos);
  const scale = Math.max(zoom, 0.01);
  const radiusX = Math.max(12, (size.width / 2 - 14) / scale - clearance.x);
  const radiusY = Math.max(12, (size.height / 2 - 22) / scale - clearance.y);
  // At the narrow end of an ellipse, adjacent glyphs are separated by at
  // least the chord length of the same angles on its smaller radius.
  const minimumRadius = count > 1 ? clearance.spacing / (2 * Math.sin(step / 2)) : 0;
  const x = Math.max(radiusX, minimumRadius, clearance.x + clearance.spacing / 2);
  const y = Math.max(radiusY, minimumRadius, clearance.y + clearance.spacing / 2);
  const fittedZoom = Math.min(zoom, (size.width / 2 - 14) / (x + clearance.x),
    (size.height / 2 - 22) / (y + clearance.y));
  // An ellipse uses the available portrait/landscape space while leaving room
  // for object names below the glyphs and the canvas controls at the bottom.
  bearings.forEach(({ id }, index) => {
    const angle = rotation + index * step;
    positions.set(id, {
      x: center.x + x * Math.cos(angle),
      y: center.y + y * Math.sin(angle),
    });
  });
  return {
    points: positions,
    edges: edges.filter(e => positions.has(e.source) && positions.has(e.target)),
    zoom: count ? fittedZoom : zoom,
  };
}
