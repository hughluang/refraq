import type { Point } from "../../atlasLayout";
import type { EdgeCurveData } from "../types";

function signedArea(poly: Point[]): number {
  let area = 0;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    area += poly[j].x * poly[i].y - poly[i].x * poly[j].y;
  }
  return area * 0.5;
}

function pointInTri(px: number, py: number, a: Point, b: Point, c: Point): boolean {
  const c1 = (b.x - a.x) * (py - a.y) - (b.y - a.y) * (px - a.x);
  const c2 = (c.x - b.x) * (py - b.y) - (c.y - b.y) * (px - b.y);
  const c3 = (a.x - c.x) * (py - c.y) - (a.y - c.y) * (px - c.x);
  return c1 >= -1e-6 && c2 >= -1e-6 && c3 >= -1e-6;
}

/**
 * Ear-clipping triangulation for simple closed polygons (returns triangle vertex indices).
 */
export function triangulateContour(rawContour: Point[]): number[] {
  const n = rawContour.length;
  if (n < 3) return [];

  // Normalize to CCW winding
  const ccw = signedArea(rawContour) >= 0;
  const indices: number[] = [];
  for (let i = 0; i < n; i++) {
    indices.push(ccw ? i : n - 1 - i);
  }

  const triangles: number[] = [];
  let guard = n * n;

  while (indices.length > 3 && guard-- > 0) {
    let earFound = false;
    const m = indices.length;
    for (let i = 0; i < m; i++) {
      const prevIdx = indices[(i + m - 1) % m];
      const currIdx = indices[i];
      const nextIdx = indices[(i + 1) % m];

      const a = rawContour[prevIdx];
      const b = rawContour[currIdx];
      const c = rawContour[nextIdx];

      const cross = (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
      if (cross <= 1e-6) continue;

      let containsOther = false;
      for (let j = 0; j < m; j++) {
        const testIdx = indices[j];
        if (testIdx === prevIdx || testIdx === currIdx || testIdx === nextIdx) continue;
        if (pointInTri(rawContour[testIdx].x, rawContour[testIdx].y, a, b, c)) {
          containsOther = true;
          break;
        }
      }
      if (containsOther) continue;

      triangles.push(prevIdx, currIdx, nextIdx);
      indices.splice(i, 1);
      earFound = true;
      break;
    }
    if (!earFound) break;
  }

  if (indices.length === 3) {
    triangles.push(indices[0], indices[1], indices[2]);
  }
  return triangles;
}

export type BorderStripData = {
  // Per vertex: x, y, nx, ny, side (-1 or +1)
  floats: Float32Array;
  vertexCount: number;
};

export function buildContourBorderStrip(contour: Point[]): BorderStripData {
  const n = contour.length;
  if (n < 3) return { floats: new Float32Array(0), vertexCount: 0 };

  const floats = new Float32Array((n + 1) * 2 * 5);
  let ptr = 0;

  for (let i = 0; i <= n; i++) {
    const pPrev = contour[(i + n - 1) % n];
    const pCurr = contour[i % n];
    const pNext = contour[(i + 1) % n];

    let dx1 = pCurr.x - pPrev.x;
    let dy1 = pCurr.y - pPrev.y;
    const l1 = Math.hypot(dx1, dy1) || 1;
    dx1 /= l1;
    dy1 /= l1;

    let dx2 = pNext.x - pCurr.x;
    let dy2 = pNext.y - pCurr.y;
    const l2 = Math.hypot(dx2, dy2) || 1;
    dx2 /= l2;
    dy2 /= l2;

    // Average outward/inward normal
    let nx = -(dy1 + dy2);
    let ny = dx1 + dx2;
    const nl = Math.hypot(nx, ny);
    if (nl < 1e-5) {
      nx = -dy1;
      ny = dx1;
    } else {
      nx /= nl;
      ny /= nl;
      const dot = nx * -dy1 + ny * dx1;
      const miter = Math.min(2.0, 1 / Math.max(0.5, dot));
      nx *= miter;
      ny *= miter;
    }

    floats[ptr++] = pCurr.x;
    floats[ptr++] = pCurr.y;
    floats[ptr++] = nx;
    floats[ptr++] = ny;
    floats[ptr++] = -1;

    floats[ptr++] = pCurr.x;
    floats[ptr++] = pCurr.y;
    floats[ptr++] = nx;
    floats[ptr++] = ny;
    floats[ptr++] = 1;
  }

  return { floats, vertexCount: (n + 1) * 2 };
}

function evalCubicBezier(p0: Point, c1: Point, c2: Point, p3: Point, t: number): Point {
  const u = 1 - t;
  const uu = u * u;
  const tt = t * t;
  return {
    x: uu * u * p0.x + 3 * uu * t * c1.x + 3 * u * tt * c2.x + tt * t * p3.x,
    y: uu * u * p0.y + 3 * uu * t * c1.y + 3 * u * tt * c2.y + tt * t * p3.y,
  };
}

function evalCubicTangent(p0: Point, c1: Point, c2: Point, p3: Point, t: number): Point {
  const u = 1 - t;
  return {
    x: 3 * u * u * (c1.x - p0.x) + 6 * u * t * (c2.x - c1.x) + 3 * t * t * (p3.x - c2.x),
    y: 3 * u * u * (c1.y - p0.y) + 6 * u * t * (c2.y - c1.y) + 3 * t * t * (p3.y - c2.y),
  };
}

/**
 * Tessellates cubic Bezier edges into indexed-free triangle ribbons.
 * Stride per vertex (13 floats):
 *   x, y, nx, ny, side, t, edgeIdx, width, r, g, b, baseAlpha, dashed
 */
export function buildEdgeRibbonBuffer(
  edges: EdgeCurveData[],
  edgeColors: Array<[number, number, number, number]>,
  segmentsPerCurve = 24,
): { floats: Float32Array; vertexCount: number } {
  const stride = 13;
  const trisPerCurve = segmentsPerCurve * 2;
  const vertsPerCurve = trisPerCurve * 3;
  const floats = new Float32Array(edges.length * vertsPerCurve * stride);
  let ptr = 0;

  const pushVertex = (
    x: number,
    y: number,
    nx: number,
    ny: number,
    side: number,
    t: number,
    edgeIdx: number,
    width: number,
    rgba: [number, number, number, number],
    alpha: number,
    dashed: number,
  ) => {
    floats[ptr++] = x;
    floats[ptr++] = y;
    floats[ptr++] = nx;
    floats[ptr++] = ny;
    floats[ptr++] = side;
    floats[ptr++] = t;
    floats[ptr++] = edgeIdx;
    floats[ptr++] = width;
    floats[ptr++] = rgba[0];
    floats[ptr++] = rgba[1];
    floats[ptr++] = rgba[2];
    floats[ptr++] = alpha;
    floats[ptr++] = dashed;
  };

  for (let ei = 0; ei < edges.length; ei++) {
    const item = edges[ei];
    const rgba = edgeColors[ei];
    const width = 1.15;
    const dashed = item.dashed ? 1 : 0;
    const pts: Array<{ p: Point; n: Point; t: number }> = [];

    for (let s = 0; s <= segmentsPerCurve; s++) {
      const t = s / segmentsPerCurve;
      const p = evalCubicBezier(item.p0, item.c1, item.c2, item.p3, t);
      const tan = evalCubicTangent(item.p0, item.c1, item.c2, item.p3, t);
      const len = Math.hypot(tan.x, tan.y) || 1;
      pts.push({ p, n: { x: -tan.y / len, y: tan.x / len }, t });
    }

    for (let s = 0; s < segmentsPerCurve; s++) {
      const a = pts[s];
      const b = pts[s + 1];
      // Triangle 1: (a-, a+, b-)
      pushVertex(a.p.x, a.p.y, a.n.x, a.n.y, -1, a.t, ei, width, rgba, item.baseAlpha, dashed);
      pushVertex(a.p.x, a.p.y, a.n.x, a.n.y, 1, a.t, ei, width, rgba, item.baseAlpha, dashed);
      pushVertex(b.p.x, b.p.y, b.n.x, b.n.y, -1, b.t, ei, width, rgba, item.baseAlpha, dashed);
      // Triangle 2: (a+, b+, b-)
      pushVertex(a.p.x, a.p.y, a.n.x, a.n.y, 1, a.t, ei, width, rgba, item.baseAlpha, dashed);
      pushVertex(b.p.x, b.p.y, b.n.x, b.n.y, 1, b.t, ei, width, rgba, item.baseAlpha, dashed);
      pushVertex(b.p.x, b.p.y, b.n.x, b.n.y, -1, b.t, ei, width, rgba, item.baseAlpha, dashed);
    }
  }

  return { floats, vertexCount: edges.length * vertsPerCurve };
}
