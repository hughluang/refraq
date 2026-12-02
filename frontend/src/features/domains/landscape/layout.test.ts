import { describe, expect, it } from "vitest";

import { domainColors } from "./domainColors";
import { centroid } from "./fillTerritory";
import { overviewRadius } from "./glyphSize";
import { layoutLandscape } from "./layout";
import { layoutPerspective } from "./perspectiveLayout";
import type { Asset, Domain, Edge } from "./types";

function entity(id: string, domainId: string | null): Asset {
  return { id, name: id, kind: "entity", description: null, domainId };
}

function reference(source: string, target: string): Edge {
  return { id: JSON.stringify([source, "reference", target]), source, target, kind: "reference", attributes: ["Location"] };
}

describe("Domain Landscape layout", () => {
  it("keeps populated ancestors and isolated objects, with no territory for empty branches", () => {
    const domains: Domain[] = [
      { id: "root", name: "Root", parentId: null },
      { id: "child", name: "Child", parentId: "root" },
      { id: "empty-child", name: "Empty child", parentId: "root" },
      { id: "empty-root", name: "Empty root", parentId: null },
    ];
    const objects = [entity("store", "child"), entity("supplier", null)];
    const layout = layoutLandscape(domains, objects, []);
    expect([...layout.points.keys()].sort()).toEqual(["store", "supplier"]);
    expect(new Set(layout.regions.map(region => region.id))).toEqual(new Set([null, "root", "child"]));
    for (const region of layout.regions.filter(region => region.depth === 0)) {
      const ring = region.path.slice(1, -1).split("L").map(pair => {
        const [x, y] = pair.split(",").map(Number);
        return { x, y };
      });
      expect(region.label).toEqual(centroid(ring));
    }
  });

  it("keeps unassigned objects and their self-references when there are no domains", () => {
    const layout = layoutLandscape([], [entity("supplier", null)], [reference("supplier", "supplier")]);
    expect(layout.regions.map(region => region.id)).toEqual([null]);
    expect(layout.glyphs.get("supplier")?.degree).toBe(1);
    expect(layout.points.get("supplier")?.x).toBeGreaterThan(0);
  });

  it("retains glyph size ratios globally and space around a densely connected object", () => {
    const hub = entity("hub", null);
    const neighbors = Array.from({ length: 96 }, (_, index) => entity(`store-${index}`, null));
    const edges = neighbors.map(({ id }) => reference(hub.id, id));
    const layout = layoutLandscape([], [hub, ...neighbors], edges);
    const hubRadius = layout.glyphs.get(hub.id)!.radius;
    const neighborRadius = layout.glyphs.get(neighbors[0].id)!.radius;
    expect(hubRadius).toBeGreaterThan(neighborRadius * 4);
    expect(overviewRadius(hubRadius, 0.02) / overviewRadius(neighborRadius, 0.02))
      .toBeCloseTo(hubRadius / neighborRadius);
    for (const width of [390, 1440]) {
      const perspective = layoutPerspective(hub.id, layout.points, edges, { width, height: 540 }, 1, { x: 120, y: 120, spacing: 56 });
      expect(perspective.points.size).toBe(97);
      expect(perspective.edges).toHaveLength(96);
      expect(perspective.points.get(hub.id)).toEqual(layout.points.get(hub.id));
      const points = neighbors.map(({ id }) => perspective.points.get(id)!);
      for (const [index, point] of points.entries()) {
        const center = perspective.points.get(hub.id)!;
        expect(Math.abs(point.x - center.x) * perspective.zoom).toBeLessThan(width / 2 - 14);
        expect(Math.abs(point.y - center.y) * perspective.zoom).toBeLessThan(540 / 2 - 22);
        expect(Math.hypot(point.x - perspective.points.get(hub.id)!.x, point.y - perspective.points.get(hub.id)!.y))
          .toBeGreaterThan(hubRadius + neighborRadius);
        for (const peer of points.slice(index + 1)) {
          expect(Math.hypot(peer.x - point.x, peer.y - point.y)).toBeGreaterThan(55.9);
        }
      }
    }
  });

  it("uses one hue per root and deepens it at each supported depth in both themes", () => {
    const domains: Domain[] = [
      ...Array.from({ length: 64 }, (_, index) => ({
        id: String(index), name: String(index), parentId: index ? String(index - 1) : null,
      })),
      { id: "sibling", name: "Sibling", parentId: "0" },
      { id: "outside", name: "Outside", parentId: null },
    ];
    for (const scheme of ["light", "dark"] as const) {
      const colors = domainColors(domains, scheme);
      const color = (id: string) => colors.get(id)!.slice(6, -1).split(" ").map(Number);
      const hue = color("0")[2];
      expect(color("outside")[2]).not.toBe(hue);
      for (let index = 1; index < 64; index++) {
        expect(color(String(index))[2]).toBe(hue);
        expect(color(String(index))[0]).toBeLessThan(color(String(index - 1))[0]);
      }
      expect(color("sibling")).toEqual(color("1"));
    }
  });
});
