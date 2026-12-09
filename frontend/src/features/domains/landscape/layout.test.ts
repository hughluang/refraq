import { describe, expect, it } from "vitest";

import { layoutAtlas } from "./atlasLayout";
import { buildRootAtlasPalettes } from "./domainColors";
import { normalizeLensMetrics, visibleLandscape } from "./lens";
import type { Asset, Domain, Edge } from "./types";

function entity(id: string, domainId: string | null, calls7d = 0): Asset {
  return {
    id,
    name: id,
    kind: "entity",
    description: null,
    domainId,
    status: "serving",
    calls7d,
    rowEstimate: null,
    runs7d: 0,
    rowsWritten7d: 0,
  };
}

function reference(source: string, target: string, attributes: string[] = []): Edge {
  return {
    id: JSON.stringify([source, "reference", target]),
    source,
    target,
    kind: "reference",
    attributes,
  };
}

function centralityRadius(inbound: number, outbound: number): number {
  return 4.4 + Math.min(7.6, Math.sqrt(inbound * 1.5 + outbound * 0.75) * 1.55);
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
      expect(region.contour.length).toBeGreaterThanOrEqual(3);
    }
  });

  it("keeps unassigned objects and their self-references when there are no domains", () => {
    const layout = layoutAtlas([], [entity("supplier", null)], [reference("supplier", "supplier")]);
    expect(layout.regions.map(region => region.id)).toEqual([null]);
    const glyph = layout.glyphs.get("supplier");
    expect(glyph?.degree).toBe(1);
    expect(glyph?.outboundCount).toBe(1);
    expect(glyph?.inboundCount).toBe(0);
    expect(layout.points.get("supplier")?.x).toBeGreaterThan(0);
    expect(layout).not.toHaveProperty("bridgeId");
    expect(layout).not.toHaveProperty("crossEdgeIds");
  });

  it("sizes symbols by inbound-weighted centrality and keeps coordinates independent of activity", () => {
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

    const assets = [hub, opsPeer1, opsPeer2, localPeer, uncategorized];
    const layout = layoutAtlas(domains, assets, edges);
    const hubGlyph = layout.glyphs.get("hub")!;
    const peerGlyph = layout.glyphs.get("sales-1")!;
    expect(hubGlyph.outboundCount).toBe(4);
    expect(hubGlyph.inboundCount).toBe(0);
    expect(hubGlyph.degree).toBe(4);
    expect(layout.glyphs.get("ops-1")?.inboundCount).toBe(1);
    expect(hubGlyph.symbolRadius).toBeCloseTo(centralityRadius(0, 4));
    expect(peerGlyph.symbolRadius).toBeCloseTo(centralityRadius(1, 0));
    expect(hubGlyph.symbolRadius).toBeGreaterThan(peerGlyph.symbolRadius);
    expect(layout).not.toHaveProperty("bridgeId");

    const hot = entity("hub", "sales-sub", 80);
    const moved = layoutAtlas(domains, [hot, opsPeer1, opsPeer2, localPeer, uncategorized], edges);
    expect(moved.points.get("hub")).toEqual(layout.points.get("hub"));
    const heat = normalizeLensMetrics([hot, opsPeer1], "heat");
    expect(heat.get("hub")?.cold).toBe(false);
    expect(heat.get("hub")?.metric).toBeCloseTo(1);
    expect(heat.get("ops-1")?.cold).toBe(true);
    expect(normalizeLensMetrics([hot], "lineage").get("hub")?.metric).toBe(0);
    expect(normalizeLensMetrics([hot], "lineage").get("hub")?.cold).toBe(false);

    const visible = visibleLandscape(assets, edges, "reference");
    expect(visible.edgeIds).toEqual(new Set(edges.map(edge => edge.id)));
    expect(visible.assetIds).toEqual(new Set(assets.map(asset => asset.id)));
    const writes = visibleLandscape(assets, [{ ...edges[0], id: "write-1", kind: "write" }], "write");
    expect(writes.assetIds).toEqual(new Set([hub.id, opsPeer1.id]));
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
