import type { Asset, Domain, Edge } from "./types";
import type { Glyph } from "./glyphSize";
import { layoutTopology } from "./topologyLayout";

type DomainId = string | null;
type Point = { x: number; y: number };
type Cluster = {
  key: string;
  points: Map<string, Point>;
  footprints: Map<DomainId, Point[]>;
  support: number[];
};

const count = 32;
const normals = Array.from({ length: count }, (_, i) => ({
  x: Math.cos(i * 2 * Math.PI / count), y: Math.sin(i * 2 * Math.PI / count),
}));
const dot = (a: Point, b: Point) => a.x * b.x + a.y * b.y;
const extent = (shape: number[]) => ({
  width: shape[0] + shape[count / 2], height: shape[count / 4] + shape[3 * count / 4],
});
const transform = (p: Point, angle: Point, offset: Point) => ({
  x: p.x * angle.x - p.y * angle.y + offset.x,
  y: p.x * angle.y + p.y * angle.x + offset.y,
});

// Tangent intersections give a convex footprint that completely encloses the
// glyphs, including their radii. The same directions are used at every level.
function polygon(support: number[]) {
  return normals.map((a, i) => {
    const j = (i + 1) % count, b = normals[j];
    const cross = a.x * b.y - a.y * b.x;
    return {
      x: (support[i] * b.y - support[j] * a.y) / cross,
      y: (support[j] * a.x - support[i] * b.x) / cross,
    };
  });
}

function center(cluster: Cluster) {
  const x = (cluster.support[0] - cluster.support[count / 2]) / 2;
  const y = (cluster.support[count / 4] - cluster.support[3 * count / 4]) / 2;
  for (const p of cluster.points.values()) { p.x -= x; p.y -= y; }
  for (const outline of cluster.footprints.values()) for (const p of outline) { p.x -= x; p.y -= y; }
  cluster.support = cluster.support.map((value, i) => value - x * normals[i].x - y * normals[i].y);
}

function objectCluster(members: Asset[], edges: Edge[], glyphs: Map<string, Glyph>): Cluster {
  const points = layoutTopology(members, edges, glyphs);
  const support = normals.map(n => {
    let distance = -Infinity;
    for (const [id, p] of points) distance = Math.max(distance, dot(n, p) + glyphs.get(id)!.radius);
    return distance;
  });
  const cluster: Cluster = { key: points.keys().next().value!, points, footprints: new Map(), support };
  center(cluster);
  return cluster;
}

// In a domain with children, its own directly held objects can occupy gaps
// between child domains. Keep each connected set's existing shape as it moves.
function directComponents(assets: Asset[], edges: Edge[]): Asset[][] {
  const neighbors = new Map(assets.map(a => [a.id, [] as string[]]));
  for (const { source, target } of edges) {
    neighbors.get(source)!.push(target);
    neighbors.get(target)!.push(source);
  }
  const remaining = new Map(assets.map(a => [a.id, a]));
  const components: Asset[][] = [];
  for (const asset of assets) {
    if (!remaining.delete(asset.id)) continue;
    const members = [asset];
    for (let i = 0; i < members.length; i++) {
      for (const neighbor of neighbors.get(members[i].id)!) {
        const found = remaining.get(neighbor);
        if (found) { remaining.delete(neighbor); members.push(found); }
      }
    }
    components.push(members);
  }
  return components;
}

type Placement = { support: number[]; offset: Point; angle: Point };
type Attachment = { local: Point; peer: Cluster; remote: Point };

// Translation differences that cause two convex footprints to overlap form
// another convex polygon (their Minkowski difference). Along a packing ray
// these translations occupy one interval, which can be skipped exactly.
function contactDistance(direction: number[], obstacles: number[][]) {
  const blocked: [number, number][] = [];
  for (const obstacle of obstacles) {
    let enter = 0, leave = Infinity;
    for (let i = 0; i < count && enter <= leave; i++) {
      const speed = direction[i];
      if (Math.abs(speed) < 1e-8) {
        if (obstacle[i] < 0) leave = -1;
      } else if (speed > 0) {
        leave = Math.min(leave, obstacle[i] / speed);
      } else {
        enter = Math.max(enter, obstacle[i] / speed);
      }
    }
    if (enter <= leave) blocked.push([enter, leave]);
  }
  blocked.sort((a, b) => a[0] - b[0]);
  let distance = 0;
  for (const [enter, leave] of blocked) {
    if (enter > distance) break;
    distance = Math.max(distance, leave + 0.01);
  }
  return distance;
}

const rays = Array.from({ length: 56 }, (_, i) => {
  const angle = (i + 0.21) * 2 * Math.PI / 56;
  const unit = { x: Math.cos(angle), y: Math.sin(angle) };
  return { unit, direction: normals.map(n => dot(unit, n)) };
});

function choosePosition(part: Cluster, placed: Map<Cluster, Placement>, combined: number[], links: Attachment[]) {
  const origin = { x: 0, y: 0 };
  const destinations = links.flatMap(link => {
    const peer = placed.get(link.peer);
    return peer ? [{ local: link.local, remote: transform(link.remote, peer.angle, peer.offset) }] : [];
  });
  let best: Placement | undefined;
  let minimum = Infinity;
  for (let rotation = 0; rotation < count; rotation += 2) {
    const angle = normals[rotation];
    const support = part.support.map((_, i) => part.support[(i - rotation + count) % count]);
    const obstacles = [...placed.values()].map(other => normals.map((n, i) =>
      other.support[i] + dot(n, other.offset) + support[(i + count / 2) % count] + 7));
    const ends = destinations.map(({ local, remote }) => {
      const rotated = transform(local, angle, origin);
      return { x: remote.x - rotated.x, y: remote.y - rotated.y };
    });
    for (const { unit, direction } of rays) {
      const distance = contactDistance(direction, obstacles);
      const offset = { x: distance * unit.x, y: distance * unit.y };
      const width = Math.max(combined[0], support[0] + offset.x) +
        Math.max(combined[count / 2], support[count / 2] - offset.x);
      const height = Math.max(combined[count / 4], support[count / 4] + offset.y) +
        Math.max(combined[3 * count / 4], support[3 * count / 4] - offset.y);
      let perimeter = 0;
      for (let i = 0; i < count; i++) perimeter += Math.max(combined[i], support[i] + distance * direction[i]);
      const wireLength = ends.reduce((sum, p) => sum + Math.hypot(p.x - offset.x, p.y - offset.y), 0);
      const score = perimeter / count + 0.22 * (width + height) + 0.12 * Math.abs(width / 1.2 - height) +
        0.24 * wireLength / Math.max(1, ends.length) + 0.04 * distance;
      if (score < minimum) { minimum = score; best = { support, angle, offset }; }
      if (!placed.size) break;
    }
  }
  return best!;
}

function pack(key: string, parts: Cluster[], edges: Edge[]): Cluster {
  // Bound the number of peer shapes in one search. These temporary batches
  // have no ownership boundary and do not produce an extra visible domain.
  if (parts.length > 32) {
    const sorted = [...parts].sort((a, b) => a.key.localeCompare(b.key, "en"));
    const batches: Cluster[] = [];
    for (let i = 0; i < sorted.length; i += 16) {
      batches.push(pack(sorted[i].key, sorted.slice(i, i + 16), edges));
    }
    return pack(key, batches, edges);
  }
  const combined = Array<number>(count).fill(-Infinity);
  const result: Cluster = { key, points: new Map(), footprints: new Map(), support: combined };
  if (!parts.length) { combined.fill(0); return result; }
  const owner = new Map<string, Cluster>();
  const attachments = new Map(parts.map(part => [part, [] as Attachment[]]));
  for (const part of parts) for (const id of part.points.keys()) owner.set(id, part);
  for (const edge of edges) {
    const a = owner.get(edge.source), b = owner.get(edge.target);
    if (!a || !b || a === b) continue;
    const from = a.points.get(edge.source)!, to = b.points.get(edge.target)!;
    attachments.get(a)!.push({ local: from, peer: b, remote: to });
    attachments.get(b)!.push({ local: to, peer: a, remote: from });
  }

  const area = (p: Cluster) => { const box = extent(p.support); return box.width * box.height; };
  const ordered = [...parts].sort((a, b) => area(b) - area(a) || a.key.localeCompare(b.key, "en"));
  const placed = new Map<Cluster, Placement>();
  for (const part of ordered) {
    const placement = choosePosition(part, placed, combined, attachments.get(part)!);
    const { angle, offset, support } = placement;
    placed.set(part, placement);
    for (const [id, point] of part.points) result.points.set(id, transform(point, angle, offset));
    for (const [id, shape] of part.footprints) result.footprints.set(id, shape.map(p => transform(p, angle, offset)));
    for (let i = 0; i < count; i++) combined[i] = Math.max(combined[i], support[i] + dot(normals[i], offset));
  }
  center(result);
  return result;
}

export function layoutDomainTopology(domains: Domain[], assets: Asset[], edges: Edge[], glyphs: Map<string, Glyph>) {
  const members = new Map<DomainId, Asset[]>([[null, []]]);
  const children = new Map<DomainId, Domain[]>();
  for (const domain of domains) {
    members.set(domain.id, []);
    const siblings = children.get(domain.parentId) ?? [];
    siblings.push(domain);
    children.set(domain.parentId, siblings);
  }
  const assetOwners = new Map<string, DomainId>();
  for (const asset of assets) {
    const id = members.has(asset.domainId) ? asset.domainId : null;
    members.get(id)!.push(asset);
    assetOwners.set(asset.id, id);
  }
  const internal = new Map<DomainId, Edge[]>();
  for (const edge of edges) {
    const owner = assetOwners.get(edge.source);
    if (owner === undefined || owner !== assetOwners.get(edge.target)) continue;
    const relations = internal.get(owner) ?? [];
    relations.push(edge);
    internal.set(owner, relations);
  }

  function domainCluster(id: DomainId): Cluster {
    const direct = members.get(id)!;
    const localEdges = internal.get(id) ?? [];
    const subdomains = id === null ? [] : children.get(id) ?? [];
    let cluster: Cluster;
    if (direct.length && !subdomains.length) {
      cluster = objectCluster(direct, localEdges, glyphs);
    } else {
      const parts = subdomains.map(child => domainCluster(child.id));
      const components = directComponents(direct, localEdges);
      if (components.length > 32) {
        parts.push(objectCluster(direct, localEdges, glyphs));
      } else {
        for (const component of components) parts.push(objectCluster(component, localEdges, glyphs));
      }
      cluster = pack(id ?? "", parts, edges);
    }
    cluster.key = id ?? "";
    cluster.support = cluster.support.map(value => Math.max(value + 16, 34));
    cluster.footprints.set(id, polygon(cluster.support));
    return cluster;
  }

  const roots = (children.get(null) ?? []).map(root => domainCluster(root.id));
  if (members.get(null)!.length) roots.push(domainCluster(null));
  const world = pack("landscape", roots, edges);
  const [right, bottom, left, top] = [0, count / 4, count / 2, 3 * count / 4].map(i => world.support[i]);
  const margin = 30;
  const landscape = right + left >= bottom + top;
  function position(p: Point) {
    const { x, y } = p;
    p.x = (landscape ? x + left : bottom - y) + margin;
    p.y = (landscape ? y + top : x + left) + margin;
  }
  for (const p of world.points.values()) position(p);
  for (const footprint of world.footprints.values()) footprint.forEach(position);
  const width = landscape ? right + left : bottom + top;
  const height = landscape ? bottom + top : right + left;
  return { points: world.points, groupFootprints: world.footprints,
    width: roots.length ? width + 2 * margin : 1, height: roots.length ? height + 2 * margin : 1 };
}
