import type { Asset, Domain, Edge } from "./types";

export const ATLAS_WIDTH = 1500;
export const ATLAS_HEIGHT = 940;

export type Point = { x: number; y: number };

export type AtlasGlyph = {
  degree: number;
  crossCount: number;
  symbolRadius: number;
};

export type AtlasRegion = {
  id: string | null;
  name: string;
  rootId: string | null;
  depth: number;
  contour: Point[];
  label: Point;
};

export type AtlasLayoutResult = {
  points: Map<string, Point>;
  glyphs: Map<string, AtlasGlyph>;
  regions: AtlasRegion[];
  bridgeId: string | null;
  crossEdgeIds: Set<string>;
  crossAssetIds: Set<string>;
  assetRootDomain: Map<string, string | null>;
};

type InternalNode = {
  asset: Asset;
  id: string;
  rootId: string | null;
  domain: DomainNode;
  x: number;
  y: number;
  degree: number;
  crossCount: number;
  symbolRadius: number;
  radius: number;
};

type DomainNode = {
  id: string | null;
  name: string;
  parentId: string | null;
  rootId: string | null;
  depth: number;
  children: DomainNode[];
  directNodes: InternalNode[];
  boundary: Point[];
};

type Subtree = {
  group: DomainNode | null;
  nodes: InternalNode[];
  parts: Subtree[];
  mass: number;
  site: Point | null;
};

type HalfPlane = { nx: number; ny: number; c: number };

const TAU = Math.PI * 2;
const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));

function mean(values: number[]) {
  return values.length ? values.reduce((a, b) => a + b, 0) / values.length : 0;
}

function clamp(v: number, lo: number, hi: number) {
  return Math.min(hi, Math.max(lo, v));
}

function lerp(a: number, b: number, t: number) {
  return a + (b - a) * t;
}

function splineSpans(controls: Point[]) {
  const third = (a: Point, b: Point): Point => ({
    x: (2 * a.x + b.x) / 3,
    y: (2 * a.y + b.y) / 3,
  });
  const mid = (a: Point, b: Point): Point => ({
    x: (a.x + b.x) / 2,
    y: (a.y + b.y) / 2,
  });
  const n = controls.length;
  const pairs = controls.map((p, i) => {
    const q = controls[(i + 1) % n];
    return [third(p, q), third(q, p)] as const;
  });
  const knots = pairs.map(([first], i) => mid(pairs[(i + n - 1) % n][1], first));
  return pairs.map(([a, b], i) => [knots[i], a, b, knots[(i + 1) % n]] as const);
}

export function domainSplineContour(controls: Point[], samplesPerSpan = 8): Point[] {
  const spans = splineSpans(controls);
  const contour: Point[] = [];
  for (const [p0, p1, p2, p3] of spans) {
    for (let i = 0; i < samplesPerSpan; i++) {
      const t = i / samplesPerSpan;
      const u = 1 - t;
      const uu = u * u;
      const tt = t * t;
      contour.push({
        x: uu * u * p0.x + 3 * uu * t * p1.x + 3 * u * tt * p2.x + tt * t * p3.x,
        y: uu * u * p0.y + 3 * uu * t * p1.y + 3 * u * tt * p2.y + tt * t * p3.y,
      });
    }
  }
  return contour;
}

function clipPoly(poly: Point[], nx: number, ny: number, limit: number): Point[] {
  const out: Point[] = [];
  if (!poly.length) return out;
  let a = poly[poly.length - 1];
  for (const b of poly) {
    const da = a.x * nx + a.y * ny - limit;
    const db = b.x * nx + b.y * ny - limit;
    if ((da > 0) !== (db > 0)) {
      const t = da / (da - db);
      out.push({ x: a.x + t * (b.x - a.x), y: a.y + t * (b.y - a.y) });
    }
    if (db <= 0) out.push(b);
    a = b;
  }
  return out;
}

function measurePoly(poly: Point[]): { area: number; x: number; y: number } {
  if (poly.length < 3) {
    if (!poly.length) return { area: 0, x: 0, y: 0 };
    return { area: 0, x: mean(poly.map(p => p.x)), y: mean(poly.map(p => p.y)) };
  }
  let sum = 0;
  let x = 0;
  let y = 0;
  let a = poly[poly.length - 1];
  for (const b of poly) {
    const k = a.x * b.y - a.y * b.x;
    sum += k;
    x += k * (a.x + b.x);
    y += k * (a.y + b.y);
    a = b;
  }
  if (Math.abs(sum) < 1e-8) {
    return { area: 0, x: mean(poly.map(p => p.x)), y: mean(poly.map(p => p.y)) };
  }
  return { area: sum / 2, x: x / (3 * sum), y: y / (3 * sum) };
}

function polySides(poly: Point[]): HalfPlane[] {
  const lines: HalfPlane[] = [];
  if (poly.length < 2) return lines;
  let a = poly[poly.length - 1];
  for (const b of poly) {
    const len = Math.hypot(b.x - a.x, b.y - a.y);
    if (len > 1e-5) {
      const nx = (b.y - a.y) / len;
      const ny = (a.x - b.x) / len;
      lines.push({ nx, ny, c: a.x * nx + a.y * ny });
    }
    a = b;
  }
  return lines;
}

function insetPoly(poly: Point[], pad: number): Point[] {
  let result = poly;
  for (const { nx, ny, c } of polySides(poly)) {
    result = clipPoly(result, nx, ny, c - pad);
    if (result.length < 3) break;
  }
  return result;
}

function envelopePoly(cell: Point[], disks: Array<{ x: number; y: number; r?: number }>, pad: number): Point[] {
  let region = cell;
  for (let i = 0; i < 48; i++) {
    const a = TAU * i / 48;
    const nx = Math.cos(a);
    const ny = Math.sin(a);
    let maximum = -Infinity;
    for (const p of disks) {
      maximum = Math.max(maximum, p.x * nx + p.y * ny + (p.r ?? 0));
    }
    if (!Number.isFinite(maximum)) continue;
    const clipped = clipPoly(region, nx, ny, maximum + pad);
    if (clipped.length >= 3) region = clipped;
  }
  return region;
}

function avgPoints(nodes: Array<{ x: number; y: number }>): Point | null {
  if (!nodes.length) return null;
  return {
    x: nodes.reduce((s, p) => s + p.x, 0) / nodes.length,
    y: nodes.reduce((s, p) => s + p.y, 0) / nodes.length,
  };
}

function polyBounds(pts: Point[]) {
  const xs = pts.map(p => p.x);
  const ys = pts.map(p => p.y);
  const minX = Math.min(...xs);
  const minY = Math.min(...ys);
  const maxX = Math.max(...xs);
  const maxY = Math.max(...ys);
  return { x: minX, y: minY, width: Math.max(1, maxX - minX), height: Math.max(1, maxY - minY) };
}

export function layoutAtlas(
  domains: Domain[],
  assets: Asset[],
  edges: Edge[],
): AtlasLayoutResult {
  const domainById = new Map(domains.map(d => [d.id, d]));

  // Keep only domains that contain at least one asset (directly or via descendants).
  const occupiedIds = new Set<string>();
  for (const asset of assets) {
    let cur = asset.domainId;
    while (cur !== null && !occupiedIds.has(cur)) {
      const dom = domainById.get(cur);
      if (!dom) break;
      occupiedIds.add(cur);
      cur = dom.parentId;
    }
  }

  const visibleDomains = domains
    .filter(d => occupiedIds.has(d.id))
    .sort((a, b) => a.id.localeCompare(b.id, "en"));

  const treeNodes = new Map<string | null, DomainNode>();
  for (const d of visibleDomains) {
    treeNodes.set(d.id, {
      id: d.id,
      name: d.name,
      parentId: d.parentId && occupiedIds.has(d.parentId) ? d.parentId : null,
      rootId: null,
      depth: 0,
      children: [],
      directNodes: [],
      boundary: [],
    });
  }

  const roots: DomainNode[] = [];
  for (const node of treeNodes.values()) {
    if (node.parentId && treeNodes.has(node.parentId)) {
      treeNodes.get(node.parentId)!.children.push(node);
    } else {
      roots.push(node);
    }
  }

  function annotateDomain(node: DomainNode, rootId: string | null, depth: number) {
    node.rootId = rootId;
    node.depth = depth;
    node.children.sort((a, b) => (a.id ?? "").localeCompare(b.id ?? "", "en"));
    for (const child of node.children) {
      annotateDomain(child, rootId, depth + 1);
    }
  }
  roots.sort((a, b) => (a.id ?? "").localeCompare(b.id ?? "", "en"));
  for (const root of roots) {
    annotateDomain(root, root.id, 0);
  }

  const hasUncategorized = assets.some(a => !a.domainId || !treeNodes.has(a.domainId));
  if (hasUncategorized) {
    const uncategorizedNode: DomainNode = {
      id: null,
      name: "",
      parentId: null,
      rootId: null,
      depth: 0,
      children: [],
      directNodes: [],
      boundary: [],
    };
    treeNodes.set(null, uncategorizedNode);
    roots.push(uncategorizedNode);
  }

  const sortedAssets = [...assets].sort((a, b) => a.id.localeCompare(b.id, "en"));
  const sortedEdges = [...edges].sort(
    (a, b) => a.source.localeCompare(b.source, "en") || a.target.localeCompare(b.target, "en") || a.kind.localeCompare(b.kind, "en"),
  );

  const nodes: InternalNode[] = [];
  const nodeById = new Map<string, InternalNode>();
  const groupBuckets = new Map<string | null, InternalNode[]>();

  for (const asset of sortedAssets) {
    const domId = asset.domainId && treeNodes.has(asset.domainId) ? asset.domainId : null;
    const domain = treeNodes.get(domId)!;
    const node: InternalNode = {
      asset,
      id: asset.id,
      rootId: domain.rootId,
      domain,
      x: 0,
      y: 0,
      degree: 0,
      crossCount: 0,
      symbolRadius: 5,
      radius: 7,
    };
    domain.directNodes.push(node);
    nodes.push(node);
    nodeById.set(node.id, node);
    const bucket = groupBuckets.get(domain.rootId) ?? [];
    bucket.push(node);
    groupBuckets.set(domain.rootId, bucket);
  }

  // Count degrees and cross-root-domain edges (unassigned assets are excluded from cross-domain status).
  const crossEdgeIds = new Set<string>();
  const crossAssetIds = new Set<string>();
  const adj = new Map<InternalNode, Map<InternalNode, number>>(nodes.map(n => [n, new Map()]));

  for (const edge of sortedEdges) {
    const s = nodeById.get(edge.source);
    const t = nodeById.get(edge.target);
    if (!s || !t) continue;
    s.degree += 1;
    if (s !== t) {
      t.degree += 1;
      adj.get(s)!.set(t, (adj.get(s)!.get(t) ?? 0) + 1);
      adj.get(t)!.set(s, (adj.get(t)!.get(s) ?? 0) + 1);
    }
    const isCross = s.rootId !== null && t.rootId !== null && s.rootId !== t.rootId;
    if (isCross) {
      crossEdgeIds.add(edge.id);
      crossAssetIds.add(s.id);
      crossAssetIds.add(t.id);
      s.crossCount += 1;
      t.crossCount += 1;
    }
  }

  let bridgeNode: InternalNode | null = null;
  for (const node of nodes) {
    if (node.crossCount <= 0) continue;
    if (
      !bridgeNode ||
      node.crossCount > bridgeNode.crossCount ||
      (node.crossCount === bridgeNode.crossCount && node.degree > bridgeNode.degree)
    ) {
      bridgeNode = node;
    }
  }
  const bridgeId = bridgeNode?.id ?? null;

  for (const node of nodes) {
    const isBridge = node.id === bridgeId;
    node.symbolRadius = isBridge
      ? 18.8
      : 4.2 + Math.sqrt(node.degree) * 1.45 + (node.crossCount > 0 ? 2.2 : 0);
    node.radius = isBridge
      ? (node.symbolRadius + 5.2) * 1.08
      : node.symbolRadius + (node.crossCount > 0 ? 4.8 : 2.2);
  }

  // Initial MDS embedding per root group (adapted from 1.html layoutAtlas)
  const center = { x: ATLAS_WIDTH * 0.48, y: ATLAS_HEIGHT * 0.50 };
  const rootGroups = roots.map(r => ({
    key: r.id,
    members: groupBuckets.get(r.id) ?? [],
    x: center.x,
    y: center.y,
  }));

  function normalize(values: number[]) {
    const lo = Math.min(...values);
    const hi = Math.max(...values);
    return values.map(v => (hi - lo < 1e-8 ? 0 : (2 * (v - lo)) / (hi - lo) - 1));
  }

  function projectMembers(members: InternalNode[]): [number[], number[]] {
    const n = members.length;
    if (n === 0) return [[], []];
    if (n === 1) return [[0], [0]];
    if (n === 2) return [[-0.6, 0.6], [0, 0]];

    const distances = members.map(a =>
      members.map(b => {
        if (a === b) return 0;
        const w = adj.get(a)!.get(b) ?? 0;
        if (w > 0) return Math.pow(Math.sqrt(Math.max(1, a.degree) * Math.max(1, b.degree)) / w, 0.45);
        // Check shared neighbors within the same group
        let shared = 0;
        for (const [peer, wa] of adj.get(a)!) {
          const wb = adj.get(b)!.get(peer);
          if (wb) shared += Math.min(wa, wb);
        }
        return shared > 0 ? 1.8 + 1 / shared : n * 1.5;
      }),
    );

    for (let k = 0; k < n; k++) {
      for (let i = 0; i < n; i++) {
        for (let j = 0; j < n; j++) {
          if (distances[i][k] + distances[k][j] < distances[i][j]) {
            distances[i][j] = distances[i][k] + distances[k][j];
          }
        }
      }
    }

    const squares = distances.map(row => row.map(v => v * v));
    const means = squares.map(mean);
    const overall = mean(means);
    const gram = squares.map((row, i) => row.map((v, j) => -0.5 * (v - means[i] - means[j] + overall)));

    function axis() {
      let v = members.map((_, i) => Math.sin((i + 1) * GOLDEN_ANGLE));
      for (let pass = 0; pass < 45; pass++) {
        const next = gram.map(row => row.reduce((sum, x, j) => sum + x * v[j], 0));
        const length = Math.hypot(...next) || 1;
        v = next.map(x => x / length);
      }
      const value = v.reduce((sum, x, i) => sum + x * gram[i].reduce((s, y, j) => s + y * v[j], 0), 0);
      for (let i = 0; i < n; i++) {
        for (let j = 0; j < n; j++) gram[i][j] -= value * v[i] * v[j];
      }
      const min = Math.min(...v);
      const max = Math.max(...v);
      return v.map(x => (max - min < 1e-8 ? 0 : ((x - min) / (max - min)) * 2 - 1));
    }

    const x = axis();
    const y = axis();
    const diameter = Math.max(1, ...distances.flat());
    for (let pass = 0; pass < 35; pass++) {
      for (let i = 1; i < n; i++) {
        for (let j = 0; j < i; j++) {
          const dx = x[i] - x[j];
          const dy = y[i] - y[j];
          const d = Math.hypot(dx, dy) || 0.001;
          const target = (2 * distances[i][j]) / diameter;
          const move = (0.16 * (target - d)) / d;
          x[i] += dx * move;
          x[j] -= dx * move;
          y[i] += dy * move;
          y[j] -= dy * move;
        }
      }
    }
    return [normalize(x), normalize(y)];
  }

  for (const [index, group] of rootGroups.entries()) {
    const members = group.members;
    if (!members.length) continue;
    const angle = Math.PI * 0.96 + (TAU * index) / rootGroups.length;
    const cx = Math.cos(angle);
    const cy = Math.sin(angle);
    const orbit = rootGroups.length > 1 ? 1 : 0;
    group.x = ATLAS_WIDTH * (0.50 + 0.30 * orbit * cx);
    group.y = ATLAS_HEIGHT * (0.50 + 0.24 * orbit * cy);

    let [u, v] = projectMembers(members);
    const size = Math.min(1.15, Math.sqrt(Math.max(1, members.length) / 9));
    const tilt = 0.30 - 0.51 * cx + 0.25 * cy;
    const cos = Math.cos(tilt);
    const sin = Math.sin(tilt);

    const lead = members.reduce((top, p) => (p.crossCount > top.crossCount ? p : top), members[0]);
    const connectors = members.filter(p => p.crossCount > 0).sort((a, b) => b.crossCount - a.crossCount);
    if (connectors.length > 1) {
      const i = members.indexOf(lead);
      const j = members.indexOf(connectors[1]);
      const dx = u[j] - u[i];
      const dy = v[j] - v[i];
      const d = Math.hypot(dx, dy) || 1;
      const along = u.map((x, k) => (x * dx + v[k] * dy) / d);
      const across = u.map((x, k) => (v[k] * dx - x * dy) / d);
      u = normalize(along);
      v = normalize(across);
    }

    const primary = Math.sign((center.x - group.x) * u[members.indexOf(lead)]) || 1;
    const density = members.reduce((s, p, i) => s + p.degree * v[i], 0);
    const secondary = connectors.length > 1
      ? Math.sign((center.y - group.y) * v[members.indexOf(lead)]) || 1
      : Math.sign(density) || 1;

    for (const [i, p] of members.entries()) {
      const along = u[i] * primary * ATLAS_WIDTH * 0.16 * size;
      const across = v[i] * secondary * ATLAS_HEIGHT * 0.11 * size;
      p.x = group.x + along * cos - across * sin;
      p.y = group.y + along * sin + across * cos;
    }

    if (lead.crossCount > 0) {
      const reach = lead.id === bridgeId ? 0.85 : 0.55 + 0.08 * cx;
      lead.x = lerp(group.x, center.x, reach);
      lead.y = lerp(group.y, center.y, lead.id === bridgeId ? 0.72 : 0.38 + 0.05 * cx);
      for (const p of members) {
        if (p === lead || p.crossCount === 0) continue;
        p.x = lerp(p.x, center.x, 0.12);
        p.y = lerp(p.y, center.y, 0.45);
      }
    }

    // Initial local separation
    for (let pass = 0; pass < 24; pass++) {
      for (let i = 0; i < members.length; i++) {
        for (let j = 0; j < i; j++) {
          const a = members[i];
          const b = members[j];
          const dx = a.x - b.x;
          const dy = a.y - b.y;
          const d = Math.hypot(dx, dy);
          const minDist = a.radius + b.radius + 14;
          if (d >= minDist) continue;
          const offset = ((minDist - d) * 0.45) / (d || 1);
          const ma = lead.crossCount && a === lead ? 0 : lead.crossCount && b === lead ? 2 : 1;
          a.x += dx * offset * ma;
          a.y += dy * offset * ma;
          b.x -= dx * offset * (2 - ma);
          b.y -= dy * offset * (2 - ma);
        }
      }
    }
  }

  // Fit nested business domain territories (clipped power diagram + C² B-spline boundaries)
  if (roots.length > 0 && nodes.length > 0) {
    fitBusinessDomains(roots);
  }

  const points = new Map<string, Point>();
  const glyphs = new Map<string, AtlasGlyph>();
  const assetRootDomain = new Map<string, string | null>();
  for (const node of nodes) {
    points.set(node.id, { x: node.x, y: node.y });
    glyphs.set(node.id, {
      degree: node.degree,
      crossCount: node.crossCount,
      symbolRadius: node.symbolRadius,
    });
    assetRootDomain.set(node.id, node.rootId);
  }

  const regions: AtlasRegion[] = [];
  function collectRegion(dom: DomainNode) {
    if (dom.boundary.length >= 3) {
      const bounds = polyBounds(dom.boundary);
      const m = measurePoly(dom.boundary);
      // Place root labels near the outer top or bottom edge, child labels at centroid
      const label = dom.depth === 0
        ? {
            x: clamp(m.x, ATLAS_WIDTH * 0.08, ATLAS_WIDTH * 0.92),
            y: m.y < ATLAS_HEIGHT * 0.5 ? Math.max(26, bounds.y - 12) : Math.min(ATLAS_HEIGHT - 22, bounds.y + bounds.height + 18),
          }
        : { x: m.x, y: m.y };
      regions.push({
        id: dom.id,
        name: dom.name,
        rootId: dom.rootId,
        depth: dom.depth,
        contour: domainSplineContour(dom.boundary),
        label,
      });
    }
    for (const child of dom.children) collectRegion(child);
  }
  for (const root of roots) collectRegion(root);

  return {
    points,
    glyphs,
    regions,
    bridgeId,
    crossEdgeIds,
    crossAssetIds,
    assetRootDomain,
  };
}

function fitBusinessDomains(roots: DomainNode[]) {
  const rect: Point[] = [
    { x: 0.03 * ATLAS_WIDTH, y: 0.05 * ATLAS_HEIGHT },
    { x: 0.97 * ATLAS_WIDTH, y: 0.05 * ATLAS_HEIGHT },
    { x: 0.97 * ATLAS_WIDTH, y: 0.92 * ATLAS_HEIGHT },
    { x: 0.03 * ATLAS_WIDTH, y: 0.92 * ATLAS_HEIGHT },
  ];

  function gatewayCenter(nodes: InternalNode[]): Point | null {
    if (!nodes.length) return null;
    const weight = (n: InternalNode) => 1 + 4 + 4 * n.crossCount;
    const total = nodes.reduce((sum, n) => sum + weight(n), 0);
    return {
      x: nodes.reduce((sum, n) => sum + n.x * weight(n), 0) / total,
      y: nodes.reduce((sum, n) => sum + n.y * weight(n), 0) / total,
    };
  }

  function buildSubtree(group: DomainNode): Subtree {
    const own = group.directNodes;
    const descendants = group.children.map(buildSubtree);
    const allNodes = own.concat(...descendants.map(d => d.nodes));
    const budget = (ns: InternalNode[]) => ns.reduce((s, n) => s + (n.radius + 6) ** 2, 0);
    const mass = 420 + budget(own) + descendants.reduce((s, d) => s + d.mass, 0);
    const parts: Subtree[] = [...descendants];
    if (own.length) {
      parts.push({
        group: null,
        nodes: own,
        parts: [],
        mass: budget(own) + 140,
        site: gatewayCenter(own),
      });
    }
    return { group, nodes: allNodes, parts, mass, site: gatewayCenter(allNodes) };
  }

  function partition(poly: Point[], pieces: Subtree[]): Point[][] {
    if (pieces.length < 2) return pieces.map(() => poly);
    const extent = measurePoly(poly);
    const total = pieces.reduce((s, p) => s + p.mass, 0) || 1;
    const known = pieces.map(p => p.site).filter((p): p is Point => Boolean(p));
    const source = avgPoints(known) ?? extent;
    const spread = Math.sqrt(Math.max(1, extent.area)) * 0.21;
    const sites = pieces.map((piece, i) => {
      const a = (TAU * i) / pieces.length;
      const near = !piece.site || known.every(p => Math.hypot(p.x - source.x, p.y - source.y) < 4);
      const p = near ? source : piece.site!;
      const separation = near ? spread : 2;
      return {
        x: extent.x + p.x - source.x + separation * Math.cos(a),
        y: extent.y + p.y - source.y + separation * Math.sin(a),
        weight: 0,
      };
    });
    const limit = 8 * (ATLAS_WIDTH * ATLAS_WIDTH + ATLAS_HEIGHT * ATLAS_HEIGHT);

    function cell(i: number): Point[] {
      const a = sites[i];
      let result = poly;
      for (let j = 0; j < sites.length && result.length >= 3; j++) {
        if (i === j) continue;
        const b = sites[j];
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        if (Math.abs(dx) < 1e-9 && Math.abs(dy) < 1e-9) continue;
        result = clipPoly(result, dx, dy, ((b.x + a.x) * dx + (b.y + a.y) * dy + a.weight - b.weight) / 2);
      }
      return result;
    }

    for (let sweep = 0; sweep < 3; sweep++) {
      for (let pass = 0; pass < 14; pass++) {
        let largestError = 0;
        for (let i = 0; i < sites.length; i++) {
          const target = (extent.area * pieces[i].mass) / total;
          if (target <= 0) continue;
          const initial = sites[i].weight;
          const error = measurePoly(cell(i)).area - target;
          largestError = Math.max(largestError, Math.abs(error) / target);
          if (Math.abs(error) < target * 0.02) continue;
          let lo = error > 0 ? initial - limit : initial;
          let hi = error > 0 ? initial : initial + limit;
          for (let j = 0; j < 20; j++) {
            sites[i].weight = (lo + hi) / 2;
            if (measurePoly(cell(i)).area < target) lo = sites[i].weight;
            else hi = sites[i].weight;
          }
        }
        if (largestError < 0.03) break;
      }
      if (sweep < 2) {
        const centers = sites.map((_, i) => measurePoly(cell(i)));
        sites.forEach((site, i) => {
          site.x += 0.8 * (centers[i].x - site.x);
          site.y += 0.8 * (centers[i].y - site.y);
          site.weight *= 0.3;
        });
      }
    }
    return sites.map((_, i) => {
      const c = cell(i);
      return c.length >= 3 ? c : poly;
    });
  }

  function contain(p: { x: number; y: number }, center: Point, limits: HalfPlane[], margin = 0) {
    const dx = p.x - center.x;
    const dy = p.y - center.y;
    let t = 1;
    for (const { nx, ny, c } of limits) {
      const slope = nx * dx + ny * dy;
      if (slope > 0) {
        t = Math.min(t, Math.max(0, (c - margin - nx * center.x - ny * center.y) / slope));
      }
    }
    p.x = center.x + t * dx;
    p.y = center.y + t * dy;
  }

  function arrange(ns: InternalNode[], poly: Point[]): Point[] {
    if (!ns.length) return poly;
    const center = measurePoly(poly);
    const source = avgPoints(ns)!;
    const limits = polySides(poly);
    const sites = ns.map(n => ({
      node: n,
      r: n.radius,
      x: n.x - source.x + center.x,
      y: n.y - source.y + center.y,
    }));

    const homes = new Map<number, { x: number; y: number }>();
    for (const s of sites) {
      if (!homes.has(s.r)) {
        const safe = insetPoly(poly, s.r + 1);
        homes.set(s.r, safe.length >= 3 ? measurePoly(safe) : center);
      }
    }

    const spread = Math.sqrt(Math.max(1, center.area) / Math.PI);
    const slots = sites.map((_, i) => {
      const angle = i * 2.39996323;
      const dx = Math.cos(angle);
      const dy = Math.sin(angle);
      let reach = Infinity;
      for (const { nx, ny, c } of limits) {
        const t = nx * dx + ny * dy;
        if (t > 0) reach = Math.min(reach, (c - nx * center.x - ny * center.y) / t);
      }
      if (!Number.isFinite(reach)) reach = spread;
      const profile = Math.min(reach * 0.94, 0.62 * reach + 0.38 * spread);
      const r = Math.sqrt((i + 0.35) / sites.length) * profile;
      return { x: center.x + dx * r, y: center.y + dy * r };
    });

    for (const s of sites.slice().sort((a, b) => b.r - a.r)) {
      let best = 0;
      let distance = Infinity;
      for (let i = 0; i < slots.length; i++) {
        const d = (s.x - slots[i].x) ** 2 + (s.y - slots[i].y) ** 2;
        if (d < distance) {
          best = i;
          distance = d;
        }
      }
      const slot = slots[best];
      slots[best] = slots[slots.length - 1];
      slots.pop();
      s.x = slot.x;
      s.y = slot.y;
      contain(s, homes.get(s.r)!, limits, s.r + 1);
    }

    for (let pass = 0; pass < 24; pass++) {
      const step = Math.max(12, ...sites.map(s => 2 * s.r + 3));
      const cells = new Map<string, typeof sites>();
      for (const s of sites) {
        const gx = Math.floor(s.x / step);
        const gy = Math.floor(s.y / step);
        for (let y = gy - 1; y <= gy + 1; y++) {
          for (let x = gx - 1; x <= gx + 1; x++) {
            for (const other of cells.get(`${x},${y}`) ?? []) {
              let dx = s.x - other.x;
              const dy = s.y - other.y;
              if (dx === 0 && dy === 0) dx = 0.01;
              const d = Math.hypot(dx, dy);
              const gap = s.r + other.r + 4;
              if (d >= gap) continue;
              const push = ((gap - d) * 0.46) / d;
              s.x += dx * push;
              s.y += dy * push;
              other.x -= dx * push;
              other.y -= dy * push;
            }
          }
        }
        const key = `${gx},${gy}`;
        const bucket = cells.get(key) ?? [];
        bucket.push(s);
        cells.set(key, bucket);
      }
      for (const s of sites) contain(s, homes.get(s.r)!, limits, s.r + 1);
    }

    for (const s of sites) {
      s.node.x = s.x;
      s.node.y = s.y;
    }
    return envelopePoly(poly, sites, 9);
  }

  function smoothBoundary(polygon: Point[], contents: Array<{ x: number; y: number; r: number }>): Point[] {
    if (polygon.length < 3) return polygon;
    const lengths = polygon.map((p, i) => {
      const q = polygon[(i + 1) % polygon.length];
      return Math.hypot(p.x - q.x, p.y - q.y);
    });
    const perimeter = lengths.reduce((a, b) => a + b, 0);
    if (perimeter < 1e-4) return polygon;

    function sample(count: number): Point[] {
      let edge = 0;
      let passed = 0;
      return Array.from({ length: count }, (_, i) => {
        const distance = (perimeter * i) / count;
        while (edge < lengths.length - 1 && passed + lengths[edge] <= distance) {
          passed += lengths[edge++];
        }
        const a = polygon[edge];
        const b = polygon[(edge + 1) % polygon.length];
        const t = (distance - passed) / (lengths[edge] || 1);
        return { x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t };
      });
    }

    function encloses(controls: Point[]) {
      const rim: Point[] = [];
      for (const seg of splineSpans(controls)) {
        for (let j = 0; j < 6; j++) {
          const t = j / 6;
          const u = 1 - t;
          const w0 = u * u * u;
          const w1 = 3 * u * u * t;
          const w2 = 3 * u * t * t;
          const w3 = t * t * t;
          rim.push({
            x: w0 * seg[0].x + w1 * seg[1].x + w2 * seg[2].x + w3 * seg[3].x,
            y: w0 * seg[0].y + w1 * seg[1].y + w2 * seg[2].y + w3 * seg[3].y,
          });
        }
      }
      return polySides(rim).every(({ nx, ny, c }) => contents.every(p => nx * p.x + ny * p.y + p.r <= c));
    }

    let count = 10;
    let controls = sample(count);
    while (count < 80 && !encloses(controls)) {
      count *= 2;
      controls = sample(count);
    }

    let smooth = controls;
    const passes = Math.ceil((count * 0.14) ** 2);
    for (let pass = 0; pass < passes; pass++) {
      smooth = smooth.map((p, i) => {
        const a = smooth[(i + count - 1) % count];
        const b = smooth[(i + 1) % count];
        return { x: (a.x + 2 * p.x + b.x) / 4, y: (a.y + 2 * p.y + b.y) / 4 };
      });
    }

    let best = controls;
    let lo = 0;
    let hi = 1;
    for (let i = 0; i < 10; i++) {
      const t = (lo + hi) / 2;
      const blended = controls.map((p, j) => ({
        x: p.x + (smooth[j].x - p.x) * t,
        y: p.y + (smooth[j].y - p.y) * t,
      }));
      if (encloses(blended)) {
        best = blended;
        lo = t;
      } else {
        hi = t;
      }
    }
    return best;
  }

  function pack(branch: Subtree, cell: Point[]): Point[] {
    if (!branch.group) return arrange(branch.nodes, cell);
    const padded = insetPoly(cell, 5);
    const inner = padded.length >= 3 ? padded : cell;
    const cells = partition(inner, branch.parts);
    const points = branch.parts.flatMap((child, i) => {
      const subCell = insetPoly(cells[i], 2);
      return pack(child, subCell.length >= 3 ? subCell : cells[i]);
    });
    const polygon = envelopePoly(cell, points, 6);
    const gap = 2.7;
    const contents: Array<{ x: number; y: number; r: number }> = branch.group.directNodes.map(n => ({
      x: n.x,
      y: n.y,
      r: n.radius + gap,
    }));
    for (const child of branch.group.children) {
      for (const p of child.boundary) contents.push({ x: p.x, y: p.y, r: gap });
    }
    branch.group.boundary = smoothBoundary(polygon, contents);
    return polygon;
  }

  const rootSubtrees = roots.map(buildSubtree);
  const allDisks = rootSubtrees.flatMap(r => r.nodes).map(n => ({ x: n.x, y: n.y, r: n.radius }));
  const minimumArea = Math.min(measurePoly(rect).area, rootSubtrees.reduce((sum, r) => sum + 9 * r.mass, 0));
  let padding = 68;
  let rootCell = allDisks.length ? envelopePoly(rect, allDisks, padding) : rect;
  while (measurePoly(rootCell).area < minimumArea - 1 && padding < ATLAS_WIDTH + ATLAS_HEIGHT) {
    padding *= 1.6;
    rootCell = envelopePoly(rect, allDisks, padding);
  }
  if (rootCell.length < 3) rootCell = rect;
  const cells = partition(rootCell, rootSubtrees);
  rootSubtrees.forEach((branch, i) => pack(branch, cells[i]));
}
