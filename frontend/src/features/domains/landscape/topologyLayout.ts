import type { Asset, Edge } from "./types";
import type { Glyph } from "./glyphSize";

type Point = { x: number; y: number };
type Vertex = Point & { id: string; radius: number; neighbors: Vertex[]; dx: number; dy: number };

function randomStream(id: string) {
  let seed = 2166136261;
  for (const character of id) seed = Math.imul(seed ^ character.charCodeAt(0), 16777619);
  return () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  };
}

function distancesFrom(source: Vertex) {
  const distances = new Map([[source, 0]]);
  const queue = [source];
  let farthest = source;
  for (let index = 0; index < queue.length; index++) {
    const vertex = queue[index];
    const distance = distances.get(vertex)!;
    for (const neighbor of vertex.neighbors) {
      if (distances.has(neighbor)) continue;
      distances.set(neighbor, distance + 1);
      queue.push(neighbor);
      farthest = neighbor;
    }
  }
  return { distances, farthest };
}

// Two sweeps along graph diameters seed long chains and branches before the
// spring simulation. Equal graph distances occur frequently among siblings.
function seedComponent(members: Vertex[]) {
  const first = distancesFrom(members[0]).farthest;
  const start = distancesFrom(first);
  const end = distancesFrom(start.farthest).distances;
  const diameter = start.distances.get(start.farthest)!;
  let branch = first;
  let widest = -1;
  for (const vertex of members) {
    const fromStart = start.distances.get(vertex)!;
    const fromEnd = end.get(vertex)!;
    vertex.x = (fromStart - fromEnd) / 2;
    const detour = fromStart + fromEnd - diameter;
    if (detour > widest) { widest = detour; branch = vertex; }
  }

  const branchDistances = distancesFrom(branch).distances;
  let opposite = branch;
  let span = -1;
  for (const vertex of members) {
    const transverse = branchDistances.get(vertex)! - Math.abs(vertex.x - branch.x);
    if (transverse > span) { span = transverse; opposite = vertex; }
  }
  const oppositeDistances = distancesFrom(opposite).distances;
  const random = randomStream(first.id);
  for (const vertex of members) {
    vertex.x = vertex.x * 49 + (random() - 0.5) * 30;
    vertex.y = (branchDistances.get(vertex)! - oppositeDistances.get(vertex)!) * 24.5 + (random() - 0.5) * 30;
  }
}

const cellKey = (column: number, row: number) => column * 1048576 + row;

function relaxComponent(members: Vertex[]) {
  const reach = 90;
  const links = members.flatMap(vertex => vertex.neighbors
    .filter(neighbor => vertex.id < neighbor.id)
    .map(neighbor => ({ first: vertex, second: neighbor })));
  // Finish with a collision-only pass so tightly connected glyphs stay individually visible.
  for (let pass = 0; pass < 80; pass++) {
    const settling = pass >= 68;
    const cells = new Map<number, Vertex[]>();
    for (const vertex of members) {
      vertex.dx = 0;
      vertex.dy = 0;
    }
    for (const vertex of members) {
      const column = Math.floor(vertex.x / reach);
      const row = Math.floor(vertex.y / reach);
      for (let cx = column - 1; cx <= column + 1; cx++) {
        for (let cy = row - 1; cy <= row + 1; cy++) {
          const nearby = cells.get(cellKey(cx, cy));
          if (!nearby) continue;
          for (const other of nearby) {
            const dx = vertex.x - other.x, dy = vertex.y - other.y;
            const distance2 = dx * dx + dy * dy;
            if (distance2 >= reach * reach) continue;
            const distance = Math.max(0.01, Math.sqrt(distance2));
            const clearance = vertex.radius + other.radius + (settling ? 5 : 11);
            const pressure = settling ? 0 : 0.0018 * (reach - distance) ** 2;
            const force = (Math.max(0, clearance - distance) * 0.56 + pressure) / distance;
            vertex.dx += dx * force;
            vertex.dy += dy * force;
            other.dx -= dx * force;
            other.dy -= dy * force;
          }
        }
      }
      const key = cellKey(column, row);
      const cell = cells.get(key);
      if (cell) cell.push(vertex);
      else cells.set(key, [vertex]);
    }
    for (const { first, second } of settling ? [] : links) {
      const dx = second.x - first.x, dy = second.y - first.y;
      const distance = Math.max(0.01, Math.hypot(dx, dy));
      const rest = 27 + first.radius + second.radius;
      const spring = (distance - rest) * 0.18 / distance;
      first.dx += dx * spring;
      first.dy += dy * spring;
      second.dx -= dx * spring;
      second.dy -= dy * spring;
    }
    for (const vertex of members) {
      const step = Math.min(0.86, 19 / Math.max(1, Math.hypot(vertex.dx, vertex.dy)));
      vertex.x += vertex.dx * step;
      vertex.y += vertex.dy * step;
    }
  }
}

// Pack the occupied parts of each component. Subsequent components can fill a
// gap between branches without landing on a vertex or cutting across its links.
function packComponents(components: Vertex[][]) {
  const clearance = 73;
  const occupied = new Map<number, Point[]>();
  let placed = 0;
  function clearAt(x: number, y: number) {
    const column = Math.floor(x / clearance), row = Math.floor(y / clearance);
    for (let cx = column - 1; cx <= column + 1; cx++) {
      for (let cy = row - 1; cy <= row + 1; cy++) {
        const marks = occupied.get(cellKey(cx, cy));
        if (marks?.some(p => (p.x - x) ** 2 + (p.y - y) ** 2 < clearance ** 2)) return false;
      }
    }
    return true;
  }
  for (const members of components) {
    const random = randomStream(members[0].id);
    const angle = random() * 2 * Math.PI;
    const sin = Math.sin(angle), cos = Math.cos(angle);
    const centerX = members.reduce((sum, v) => sum + v.x, 0) / members.length;
    const centerY = members.reduce((sum, v) => sum + v.y, 0) / members.length;
    for (const vertex of members) {
      const x = vertex.x - centerX, y = vertex.y - centerY;
      vertex.x = x * cos - y * sin;
      vertex.y = x * sin + y * cos;
    }
    const marks: Point[] = members.map(v => ({ x: v.x, y: v.y }));
    for (const vertex of members) {
      for (const neighbor of vertex.neighbors) {
        if (vertex.id >= neighbor.id) continue;
        const dx = neighbor.x - vertex.x, dy = neighbor.y - vertex.y;
        const steps = Math.ceil(Math.hypot(dx, dy) / clearance);
        for (let i = 1; i < steps; i++) marks.push({ x: vertex.x + dx * i / steps, y: vertex.y + dy * i / steps });
      }
    }
    let x = 0, y = 0;
    if (placed) {
      // Sample the existing footprint first, then expand the search. Small
      // disconnected islands and isolates can settle in its interior too.
      const radius = 43 * Math.sqrt(placed + members.length);
      const phase = random() * 2 * Math.PI;
      for (let attempt = 1; ; attempt++) {
        const direction = phase + attempt * 2.39996323;
        const distance = radius * (random() ** 0.5 + Math.floor((attempt - 1) / 30) * 0.22);
        x = 1.22 * distance * Math.cos(direction);
        y = 0.82 * distance * Math.sin(direction);
        if (marks.every(p => clearAt(p.x + x, p.y + y))) break;
      }
    }
    for (const vertex of members) { vertex.x += x; vertex.y += y; }
    for (const mark of marks) {
      mark.x += x;
      mark.y += y;
      const key = cellKey(Math.floor(mark.x / clearance), Math.floor(mark.y / clearance));
      const cell = occupied.get(key);
      if (cell) cell.push(mark);
      else occupied.set(key, [mark]);
    }
    placed += members.length;
  }
}

export function layoutTopology(assets: Asset[], edges: Edge[], glyphs: Map<string, Glyph>) {
  const vertices = new Map<string, Vertex>();
  const ordered = [...assets].sort((a, b) => a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
  for (const asset of ordered) {
    vertices.set(asset.id, { id: asset.id, radius: glyphs.get(asset.id)!.radius, x: 0, y: 0, dx: 0, dy: 0, neighbors: [] });
  }
  for (const edge of edges) {
    const from = vertices.get(edge.source), to = vertices.get(edge.target);
    if (!from || !to || from === to) continue;
    from.neighbors.push(to);
    to.neighbors.push(from);
  }
  for (const vertex of vertices.values()) {
    vertex.neighbors = [...new Set(vertex.neighbors)].sort((a, b) => a.id < b.id ? -1 : 1);
  }
  const seen = new Set<Vertex>();
  const components: Vertex[][] = [];
  for (const vertex of vertices.values()) {
    if (seen.has(vertex)) continue;
    const members = [vertex];
    seen.add(vertex);
    for (let index = 0; index < members.length; index++) {
      for (const neighbor of members[index].neighbors) {
        if (seen.has(neighbor)) continue;
        members.push(neighbor);
        seen.add(neighbor);
      }
    }
    if (members.length > 1) {
      seedComponent(members);
      relaxComponent(members);
    }
    components.push(members);
  }
  components.sort((a, b) => b.length - a.length);
  packComponents(components);

  const points = new Map<string, Point>();
  for (const { id, x, y } of vertices.values()) points.set(id, { x, y });
  return points;
}
