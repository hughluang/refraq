import type { Edge } from "./types";
import type { Glyph } from "./glyphSize";

type Point = { x: number; y: number };
type Plane = Point & { limit: number };
type Node = Point & { id: string; radius: number };

export function convexHull(points: Point[]) {
  if (points.length < 2) return [...points];
  const sorted = [...points].sort((a, b) => a.x - b.x || a.y - b.y);
  function half(sequence: Point[]) {
    const result: Point[] = [];
    for (const p of sequence) {
      while (result.length >= 2) {
        const b = result[result.length - 1], a = result[result.length - 2];
        if ((b.x - a.x) * (p.y - a.y) > (b.y - a.y) * (p.x - a.x)) break;
        result.pop();
      }
      result.push(p);
    }
    result.pop();
    return result;
  }
  return half(sorted).concat(half(sorted.reverse()));
}

function inwardLimits(polygon: Point[], center: Point): Plane[] {
  const planes: Plane[] = [];
  for (let i = 0; i < polygon.length; i++) {
    const a = polygon[i], b = polygon[(i + 1) % polygon.length];
    const length = Math.hypot(b.x - a.x, b.y - a.y);
    if (!length) continue;
    let x = (b.y - a.y) / length, y = (a.x - b.x) / length;
    let limit = x * (a.x - center.x) + y * (a.y - center.y);
    if (limit < 0) { x = -x; y = -y; limit = -limit; }
    planes.push({ x, y, limit });
  }
  return planes;
}

function rayExtent(planes: Plane[], ux: number, uy: number, inset: number) {
  let distance = Infinity;
  for (const plane of planes) {
    const facing = plane.x * ux + plane.y * uy;
    if (facing > 1e-8) distance = Math.min(distance, (plane.limit - inset) / facing);
  }
  return Math.max(0, distance);
}

export function centroid(polygon: Point[]) {
  // Local coordinates keep the area-weighted sum stable away from the origin.
  const base = polygon[0];
  let area = 0, x = 0, y = 0;
  for (let i = 1; i + 1 < polygon.length; i++) {
    const a = polygon[i], b = polygon[i + 1];
    const ax = a.x - base.x, ay = a.y - base.y;
    const bx = b.x - base.x, by = b.y - base.y;
    const triangle = Math.abs(ax * by - bx * ay);
    area += triangle; x += triangle * (ax + bx); y += triangle * (ay + by);
  }
  return area ? { x: base.x + x / (3 * area), y: base.y + y / (3 * area) } : base;
}

function clearOverlaps(nodes: Node[], planes: Plane[]) {
  const diameter = 2 * nodes.reduce((r, node) => Math.max(r, node.radius), 0) + 3;
  for (let pass = 0; pass < 64; pass++) {
    const cells = new Map<string, Node[]>();
    let largest = 0;
    for (const node of nodes) {
      const cx = Math.floor(node.x / diameter), cy = Math.floor(node.y / diameter);
      for (let col = cx - 1; col <= cx + 1; col++) {
        for (let row = cy - 1; row <= cy + 1; row++) {
          for (const peer of cells.get(col + "/" + row) ?? []) {
            let dx = node.x - peer.x, dy = node.y - peer.y;
            const distance = Math.hypot(dx, dy);
            const overlap = node.radius + peer.radius + 2 - distance;
            if (overlap <= 0.01) continue;
            largest = Math.max(largest, overlap);
            if (distance) { dx /= distance; dy /= distance; }
            else { dx = Math.cos(pass + 1); dy = Math.sin(pass + 1); }
            const step = overlap * 0.51;
            node.x += dx * step; node.y += dy * step;
            peer.x -= dx * step; peer.y -= dy * step;
          }
        }
      }
      const key = cx + "/" + cy;
      const bucket = cells.get(key);
      if (bucket) bucket.push(node); else cells.set(key, [node]);
    }
    for (const node of nodes) {
      for (const plane of planes) {
        const excess = node.x * plane.x + node.y * plane.y + node.radius + 2 - plane.limit;
        if (excess <= 0) continue;
        largest = Math.max(largest, excess);
        node.x -= excess * plane.x; node.y -= excess * plane.y;
      }
    }
    if (largest < 0.02) break;
  }
}

// Slice a convex cell through its area centroid into triangles and put a
// deterministic, area-proportional set of sample points in each triangle.
function sampleTerritory(polygon: Point[], center: Point, quantity: number) {
  const sides = polygon.map(p => ({ x: p.x - center.x, y: p.y - center.y }));
  const areas = sides.map((a, i) => {
    const b = sides[(i + 1) % sides.length];
    return Math.abs(a.x * b.y - b.x * a.y) / 2;
  });
  const area = areas.reduce((sum, value) => sum + value, 0);
  const samples: Point[] = [];
  let cumulative = 0;
  for (let i = 0; i < sides.length; i++) {
    cumulative += areas[i];
    const end = Math.round(quantity * cumulative / area);
    const a = sides[i], b = sides[(i + 1) % sides.length];
    for (let j = samples.length; j < end; j++) {
      const radial = Math.sqrt(((j + 1) * 0.7548776662466927) % 1);
      const lateral = ((j + 1) * 0.5698402909980532) % 1;
      samples.push({
        x: radial * (a.x + lateral * (b.x - a.x)),
        y: radial * (a.y + lateral * (b.y - a.y)),
      });
    }
  }
  return { area, samples };
}

// Each sample pulls its nearest glyph into vacant space. A weak spring on
// each real link keeps connected neighborhoods together as the gaps close.
function distribute(nodes: Node[], polygon: Point[], center: Point, planes: Plane[], edges: Edge[]) {
  if (nodes.length < 2) return;
  const samplesPerNode = 12;
  const { area, samples } = sampleTerritory(polygon, center, nodes.length * samplesPerNode);
  const spacing = Math.sqrt(area / nodes.length);
  const indices = new Map(nodes.map((n, i) => [n.id, i]));
  const degree = new Uint32Array(nodes.length);
  const links = edges.filter(e => e.source !== e.target).map(edge => {
    const a = indices.get(edge.source)!, b = indices.get(edge.target)!;
    degree[a]++; degree[b]++;
    const original = Math.hypot(nodes[a].x - nodes[b].x, nodes[a].y - nodes[b].y);
    const rest = Math.max(spacing * 0.37, Math.min(spacing * 0.8, original));
    return { a, b, rest };
  });
  const xs = new Float64Array(nodes.map(n => n.x)), ys = new Float64Array(nodes.map(n => n.y));
  const dx = new Float64Array(nodes.length), dy = new Float64Array(nodes.length);
  const votes = new Uint32Array(nodes.length), prices = new Float64Array(nodes.length);
  const binSize = 1.5 * spacing;
  const binKey = (cx: number, cy: number) => cx * 1048576 + cy;
  for (let pass = 0; pass < 14; pass++) {
    dx.fill(0); dy.fill(0); votes.fill(0);
    const bins = new Map<number, number[]>();
    for (let i = 0; i < nodes.length; i++) {
      const key = binKey(Math.floor(xs[i] / binSize), Math.floor(ys[i] / binSize));
      const bucket = bins.get(key);
      if (bucket) bucket.push(i); else bins.set(key, [i]);
    }
    const maxPrice = prices.reduce((a, b) => Math.max(a, b), 0);
    for (const sample of samples) {
      const col = Math.floor(sample.x / binSize), row = Math.floor(sample.y / binSize);
      let nearest = -1, best = Infinity;
      for (let ring = 0; ; ring++) {
        for (let cx = col - ring; cx <= col + ring; cx++) {
          for (let cy = row - ring; cy <= row + ring; cy++) {
            if (ring && cx !== col - ring && cx !== col + ring && cy !== row - ring && cy !== row + ring) continue;
            const bucket = bins.get(binKey(cx, cy));
            if (!bucket) continue;
            for (const i of bucket) {
              const ux = xs[i] - sample.x, uy = ys[i] - sample.y;
              const cost = ux * ux + uy * uy - prices[i];
              if (cost < best) { nearest = i; best = cost; }
            }
          }
        }
        const remaining = Math.min(sample.x - (col - ring) * binSize, (col + ring + 1) * binSize - sample.x,
          sample.y - (row - ring) * binSize, (row + ring + 1) * binSize - sample.y);
        if (remaining * remaining - maxPrice > best) break;
      }
      dx[nearest] += sample.x - xs[nearest]; dy[nearest] += sample.y - ys[nearest];
      votes[nearest]++;
    }
    for (let i = 0; i < nodes.length; i++) {
      const share = 0.55 / Math.max(1, votes[i]);
      dx[i] *= share; dy[i] *= share;
      // Let undersupplied glyphs claim more space on the next pass while
      // retaining local variation in density around heavily connected nodes.
      const desired = samplesPerNode * (degree[i] ? 0.93 : 1.12);
      prices[i] = 0.92 * prices[i] + spacing * spacing * 0.12 * (desired - votes[i]) / samplesPerNode;
    }
    for (const { a, b, rest } of links) {
      const vx = xs[b] - xs[a], vy = ys[b] - ys[a];
      const length = Math.hypot(vx, vy);
      if (length <= rest) continue;
      const spring = 0.23 * (length - rest) / length;
      const first = spring / Math.sqrt(degree[a]), second = spring / Math.sqrt(degree[b]);
      dx[a] += vx * first; dy[a] += vy * first;
      dx[b] -= vx * second; dy[b] -= vy * second;
    }
    for (let i = 0; i < nodes.length; i++) {
      xs[i] += dx[i]; ys[i] += dy[i];
      for (const plane of planes) {
        const excess = xs[i] * plane.x + ys[i] * plane.y + nodes[i].radius + 3 - plane.limit;
        if (excess > 0) { xs[i] -= excess * plane.x; ys[i] -= excess * plane.y; }
      }
    }
  }
  nodes.forEach((node, i) => { node.x = xs[i]; node.y = ys[i]; });
}

// Keep the angular order and relative radial depth of the original constellation.
// Both limits are exact ray intersections with the convex source and target edges.
export function remapMembers(ids: string[], positions: Map<string, Point>, glyphs: Map<string, Glyph>, polygon: Point[], edges: Edge[]) {
  if (polygon.length < 3) return;
  const target = centroid(polygon);
  const nodes = [...ids].sort().map(id => ({ id, ...positions.get(id)!, radius: glyphs.get(id)!.radius }));
  const center = {
    x: nodes.reduce((s, n) => s + n.x, 0) / nodes.length,
    y: nodes.reduce((s, n) => s + n.y, 0) / nodes.length,
  };
  const hull = convexHull(nodes);
  const destination = inwardLimits(polygon, target);
  const source = inwardLimits(hull, center);
  const radial = source.length >= 3 && source.every(plane => plane.limit > 1e-5);
  const longest = nodes.reduce((m, n) => Math.max(m, Math.hypot(n.x - center.x, n.y - center.y)), 0);
  const margin = nodes.reduce((m, n) => Math.max(m, n.radius), 0) + 5;
  for (const node of nodes) {
    const dx = node.x - center.x, dy = node.y - center.y;
    const theta = Math.atan2(dy, dx), ux = Math.cos(theta), uy = Math.sin(theta);
    const before = radial ? rayExtent(source, ux, uy, 0) : longest;
    const after = rayExtent(destination, ux, uy, margin);
    const fraction = before ? Math.min(1, Math.hypot(dx, dy) / before) : 0;
    const radius = fraction * after;
    node.x = radius * ux; node.y = radius * uy;
  }
  distribute(nodes, polygon, target, destination, edges);
  clearOverlaps(nodes, destination);
  for (const node of nodes) positions.set(node.id, { x: target.x + node.x, y: target.y + node.y });
}
