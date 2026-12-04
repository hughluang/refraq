import { describe, expect, it } from "vitest";

import { layoutAtlas } from "./atlasLayout";
import { buildRootAtlasPalettes } from "./domainColors";
import type { Asset, Domain, Edge } from "./types";

function entity(id: string, domainId: string | null): Asset {
  return { id, name: id, kind: "entity", description: null, domainId };
}

function reference(source: string, target: string): Edge {
  return { id: JSON.stringify([source, "reference", target]), source, target, kind: "reference", attributes: ["Location"] };
}

describe("Domain Landscape atlas layout", () => {
  it("keeps populated ancestors and isolated objects, with no territory for empty branches", () => {
    const domains: Domain[] = [
      { id: "root", name: "Root", parentId: null },
      { id: "child", name: "Child", parentId: "root" },
      { id: "empty-child", name: "Empty child", parentId: "root" },
      { id: "empty-root", name: "Empty root", parentId: null },
    ];
    const objects = [entity("store", "child"), entity("supplier", null)];
    const layout = layoutAtlas(domains, objects, []);
    expect([...layout.points.keys()].sort()).toEqual(["store", "supplier"]);
    expect(new Set(layout.regions.map(region => region.id))).toEqual(new Set([null, "root", "child"]));
    for (const region of layout.regions) {
      expect(region.path.startsWith("M")).toBe(true);
      expect(region.path.endsWith("Z")).toBe(true);
    }
  });

  it("keeps unassigned objects and their self-references when there are no domains", () => {
    const layout = layoutAtlas([], [entity("supplier", null)], [reference("supplier", "supplier")]);
    expect(layout.regions.map(region => region.id)).toEqual([null]);
    expect(layout.glyphs.get("supplier")?.degree).toBe(1);
    expect(layout.points.get("supplier")?.x).toBeGreaterThan(0);
    expect(layout.crossEdgeIds.size).toBe(0);
    expect(layout.bridgeId).toBeNull();
  });

  it("identifies cross-root-domain edges, bridge asset, and preserves degree-based sizing", () => {
    const domains: Domain[] = [
      { id: "sales", name: "Sales", parentId: null },
      { id: "sales-sub", name: "Sales Sub", parentId: "sales" },
      { id: "ops", name: "Ops", parentId: null },
    ];
    const hub = entity("hub", "sales-sub");
    const opsPeer1 = entity("ops-1", "ops");
    const opsPeer2 = entity("ops-2", "ops");
    const localPeer = entity("sales-1", "sales");
    const uncategorized = entity("unassigned", null);
    const edges = [
      reference(hub.id, opsPeer1.id),
      reference(hub.id, opsPeer2.id),
      reference(hub.id, localPeer.id),
      reference(hub.id, uncategorized.id),
    ];

    const layout = layoutAtlas(domains, [hub, opsPeer1, opsPeer2, localPeer, uncategorized], edges);
    expect(layout.bridgeId).toBe("hub");
    expect(layout.crossEdgeIds.size).toBe(2);
    expect(layout.glyphs.get("hub")?.crossCount).toBe(2);
    expect(layout.glyphs.get("hub")!.symbolRadius).toBeGreaterThan(layout.glyphs.get("sales-1")!.symbolRadius * 2);
    expect(layout.crossAssetIds).toEqual(new Set(["hub", "ops-1", "ops-2"]));
  });

  it("assigns a distinct hue to each root in both themes", () => {
    const domains: Domain[] = [
      { id: "0", name: "0", parentId: null },
      { id: "outside", name: "Outside", parentId: null },
    ];
    for (const scheme of ["light", "dark"] as const) {
      const palettes = buildRootAtlasPalettes(domains, scheme);
      expect(palettes.get("0")?.hue).not.toBe(palettes.get("outside")?.hue);
      expect(palettes.get("0")?.tones).toHaveLength(5);
      expect(palettes.get(null)?.tones).toHaveLength(5);
    }
  });
});
