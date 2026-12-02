import type { Asset, Domain, Edge } from "./types";
import type { Glyph } from "./glyphSize";
import { centroid, convexHull, remapMembers } from "./fillTerritory";

type Point = { x: number; y: number };
type Disk = Point & { radius: number };
type Bounds = Point & { width: number; height: number };
type Plane = { nx: number; ny: number; limit: number };
type DomainId = string | null;

export type Region = {
  id: DomainId;
  depth: number;
  count: number;
  bounds: Bounds;
  label: Point;
  path: string;
};

function boundsOf(points: Point[]): Bounds {
  const x = Math.min(...points.map(p => p.x)), y = Math.min(...points.map(p => p.y));
  return { x, y, width: Math.max(...points.map(p => p.x)) - x, height: Math.max(...points.map(p => p.y)) - y };
}

function borders(points: Point[]) {
  const planes: Plane[] = [];
  for (const [i, a] of points.entries()) {
    const b = points[(i + 1) % points.length];
    const dx = b.x - a.x, dy = b.y - a.y, length = Math.hypot(dx, dy);
    if (length < 1e-6) continue;
    const nx = dy / length, ny = -dx / length;
    planes.push({ nx, ny, limit: nx * a.x + ny * a.y });
  }
  return planes;
}

function clearance(point: Point, planes: Plane[]) {
  let distance = Infinity;
  for (const { nx, ny, limit } of planes) distance = Math.min(distance, limit - nx * point.x - ny * point.y);
  return distance;
}

function clip(polygon: Point[], { nx, ny, limit }: Plane) {
  const result: Point[] = [];
  for (const [i, a] of polygon.entries()) {
    const b = polygon[(i + 1) % polygon.length];
    const da = nx * a.x + ny * a.y - limit, db = nx * b.x + ny * b.y - limit;
    if (da <= 0) result.push(a);
    if ((da < 0 && db > 0) || (da > 0 && db < 0)) {
      const fraction = da / (da - db);
      result.push({ x: a.x + (b.x - a.x) * fraction, y: a.y + (b.y - a.y) * fraction });
    }
  }
  return result;
}

type Core = { id: DomainId; points: Point[]; members: string[]; children: Core[]; edges: Edge[] };
type Site = Point & { mass: number; weight: number };

function area(polygon: Point[]) {
  let twiceArea = 0;
  for (const [i, p] of polygon.entries()) {
    const q = polygon[(i + 1) % polygon.length];
    twiceArea += p.x * q.y - p.y * q.x;
  }
  return Math.abs(twiceArea) / 2;
}

function center(points: Point[]) {
  let x = 0, y = 0;
  for (const p of points) { x += p.x; y += p.y; }
  return { x: x / points.length, y: y / points.length };
}

// The power distance to each site defines a single consistent winner at every
// point in the parent. Intersecting its pairwise bisectors leaves no unowned
// triangle at a triple junction. Weights control area; positions come from
// the existing relation layout.
function partition(container: Point[], sites: Site[]) {
  if (sites.length <= 1) return sites.map(() => container);
  const sourceBounds = boundsOf(sites), targetBounds = boundsOf(container);
  const anchor = center(container);
  const walls = borders(container);
  for (const [i, site] of sites.entries()) {
    // Map the sibling pattern into the new parent and pull exterior sites
    // inside it. A tiny deterministic offset resolves coincident centers.
    const fx = sourceBounds.width > 1e-7 ? (site.x - sourceBounds.x) / sourceBounds.width - 0.5 : 0;
    const fy = sourceBounds.height > 1e-7 ? (site.y - sourceBounds.y) / sourceBounds.height - 0.5 : 0;
    const dx = (fx * 0.92 + 0.0005 * Math.cos(i * 2.4)) * targetBounds.width;
    const dy = (fy * 0.92 + 0.0005 * Math.sin(i * 2.4)) * targetBounds.height;
    let scale = 1;
    for (const { nx, ny, limit } of walls) {
      const projection = nx * dx + ny * dy;
      if (projection > 0) scale = Math.min(scale, 0.88 * (limit - nx * anchor.x - ny * anchor.y) / projection);
    }
    site.x = anchor.x + dx * scale;
    site.y = anchor.y + dy * scale;
  }
  function cell(site: Site) {
    let polygon = container;
    for (const other of sites) {
      if (site === other) continue;
      const nx = other.x - site.x, ny = other.y - site.y;
      const limit = (nx * (other.x + site.x) + ny * (other.y + site.y) + site.weight - other.weight) / 2;
      polygon = clip(polygon, { nx, ny, limit });
    }
    return polygon;
  }
  const total = sites.reduce((sum, site) => sum + site.mass, 0);
  const containerArea = area(container), target = sites.map(site => containerArea * site.mass / total);
  const spanSquared = targetBounds.width ** 2 + targetBounds.height ** 2;
  let polygons = sites.map(cell);
  for (let pass = 0; pass < 70; pass++) {
    if (polygons.every((p, i) => Math.abs(area(p) - target[i]) < target[i] * 0.025)) break;
    for (const [i, site] of sites.entries()) {
      const wanted = target[i];
      const current = area(cell(site));
      if (Math.abs(current - wanted) < wanted * 0.015) continue;
      // Cell area increases monotonically with its own weight. Bracket the
      // solution using the weights of its peers, then bisect. A cell that
      // briefly disappears during a sweep can therefore always recover.
      let low = current < wanted ? site.weight : Math.min(...sites.map(s => s.weight)) - spanSquared;
      let high = current > wanted ? site.weight : Math.max(...sites.map(s => s.weight)) + spanSquared;
      for (let step = 0; step < 42; step++) {
        site.weight = (low + high) / 2;
        const actual = area(cell(site));
        if (Math.abs(actual - wanted) < wanted * 0.008) break;
        if (actual < wanted) low = site.weight;
        else high = site.weight;
      }
    }
    polygons = sites.map(cell);
  }
  return polygons;
}

function labelSeat(polygon: Point[], bounds: Bounds, members: Disk[]) {
  const planes = borders(polygon);
  let best = polygon[0], bestScore = -Infinity;
  for (let row = 1; row < 16; row++) {
    for (let column = 1; column < 16; column++) {
      const point = { x: bounds.x + bounds.width * column / 16, y: bounds.y + bounds.height * row / 16 };
      let space = clearance(point, planes);
      if (space <= 0) continue;
      for (const member of members) space = Math.min(space, Math.hypot(member.x - point.x, member.y - point.y) - member.radius);
      const score = space - bounds.height * row / 160 - bounds.width * Math.abs(column - 8) / 400;
      if (score > bestScore) { best = point; bestScore = score; }
    }
  }
  return best;
}

export function layoutOwnership(
  domains: Domain[], assets: Asset[], initialPoints: Map<string, Point>, glyphs: Map<string, Glyph>,
  footprints: Map<DomainId, Point[]>, edges: Edge[],
) {
  const positions = new Map(initialPoints);
  const cores = new Map<DomainId, Core>();
  for (const [id, points] of footprints) cores.set(id, { id, points, members: [], children: [], edges: [] });
  const owner = new Map<string, Core>();
  for (const asset of assets) {
    const core = cores.get(asset.domainId) ?? cores.get(null)!;
    core.members.push(asset.id);
    owner.set(asset.id, core);
  }
  for (const edge of edges) {
    const from = owner.get(edge.source);
    if (from && from === owner.get(edge.target)) from.edges.push(edge);
  }
  const roots: Core[] = [];
  for (const domain of domains) {
    const core = cores.get(domain.id)!;
    const siblings = domain.parentId ? cores.get(domain.parentId)!.children : roots;
    siblings.push(core);
  }
  const compareKeys = (a: Core, b: Core) => String(a.id).localeCompare(String(b.id), "en");
  roots.sort(compareKeys);
  for (const core of cores.values()) {
    core.members.sort();
    core.children.sort(compareKeys);
  }
  if (cores.has(null)) roots.push(cores.get(null)!);
  const regions: Region[] = [];
  if (!roots.length) return { points: positions, regions };
  const subtreeCounts = new Map<Core, number>();
  function countMembers(core: Core): number {
    const count = core.members.length + core.children.reduce((sum, child) => sum + countMembers(child), 0);
    subtreeCounts.set(core, count);
    return count;
  }
  roots.forEach(countMembers);
  const sourceSite = (core: Core): Site => ({ ...center(core.points), mass: area(core.points), weight: 0 });
  function enclose(core: Core, polygon: Point[], depth: number) {
    const sites = core.children.map(sourceSite);
    if (core.members.length) {
      const direct = core.members.map(id => positions.get(id)!);
      const assetsInChildren = core.children.reduce((sum, child) => sum + subtreeCounts.get(child)!, 0);
      const perMember = assetsInChildren ? sites.reduce((sum, site) => sum + site.mass, 0) / assetsInChildren : 3500;
      sites.push({ ...center(direct), mass: core.members.length * perMember, weight: 0 });
    }
    const cells = partition(polygon, sites);
    if (core.members.length) remapMembers(core.members, positions, glyphs, cells[cells.length - 1], core.edges);
    core.children.forEach((child, i) => enclose(child, cells[i], depth + 1));
    const bounds = boundsOf(polygon);
    const seat = core.members.length ? cells[cells.length - 1] : polygon;
    const members = core.members.map(id => ({ ...positions.get(id)!, radius: glyphs.get(id)!.radius }));
    const label = depth === 0 ? centroid(polygon) : labelSeat(seat, boundsOf(seat), members);
    const path = polygon.map((p, i) => `${i ? "L" : "M"}${p.x},${p.y}`).join("") + "Z";
    regions.push({ id: core.id, depth, count: subtreeCounts.get(core)!, bounds, label, path });
  }
  const outline = convexHull(roots.flatMap(core => core.points));
  const cells = partition(outline, roots.map(sourceSite));
  roots.forEach((root, i) => enclose(root, cells[i], 0));
  regions.sort((a, b) => a.depth - b.depth || b.count - a.count);
  return { points: positions, regions };
}
