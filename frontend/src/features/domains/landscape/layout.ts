import type { Asset, Domain, Edge } from "./types";
import { sizeGlyphs } from "./glyphSize";
import { layoutOwnership } from "./ownershipRegions";
import { layoutDomainTopology } from "./domainTopology";

type Point = { x: number; y: number };

// Put the caption on the side of the object with fewer steep connections.
export function labelsAbove(points: Map<string, Point>, edges: Edge[]) {
  const pressure = new Map<string, number>();
  for (const edge of edges) {
    const from = points.get(edge.source)!, to = points.get(edge.target)!;
    const dx = to.x - from.x, dy = to.y - from.y;
    if (!dy) continue;
    const weight = (Math.abs(dy) / Math.hypot(dx, dy)) ** 4 * Math.sign(dy);
    pressure.set(edge.source, (pressure.get(edge.source) ?? 0) + weight);
    pressure.set(edge.target, (pressure.get(edge.target) ?? 0) - weight);
  }
  return new Set([...pressure].filter(([, weight]) => weight > 0.1).map(([id]) => id));
}

export function layoutLandscape(domains: Domain[], assets: Asset[], edges: Edge[]) {
  const byId = new Map(domains.map(domain => [domain.id, domain]));
  const occupiedDomains = new Set<string>();
  for (const asset of assets) {
    let id = asset.domainId;
    while (id !== null && !occupiedDomains.has(id)) {
      const domain = byId.get(id);
      if (!domain) break;
      occupiedDomains.add(id);
      id = domain.parentId;
    }
  }
  const visibleDomains = domains.filter(domain => occupiedDomains.has(domain.id));
  const glyphs = sizeGlyphs(assets, edges);
  const topology = layoutDomainTopology(visibleDomains, assets, edges, glyphs);
  // The partition fits each constellation to its territory and returns its final coordinates.
  const { regions, points } = layoutOwnership(visibleDomains, assets, topology.points, glyphs, topology.groupFootprints, edges);
  return { points, regions, glyphs, width: topology.width, height: topology.height };
}

export type LandscapeLayout = ReturnType<typeof layoutLandscape>;
