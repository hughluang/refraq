// @vitest-environment jsdom

import { describe, expect, it, vi } from "vitest";

import { ATLAS_HEIGHT, ATLAS_WIDTH, layoutAtlas } from "./atlasLayout";
import { buildRootAtlasPalettes } from "./domainColors";
import { AtlasEngine } from "./engine/AtlasEngine";
import type { AtlasSceneInput, GpuSurface } from "./engine/types";
import type { LandscapeData } from "./types";

const sampleData: LandscapeData = {
  domains: [
    { id: "dom-sales", name: "Sales", parentId: null },
    { id: "dom-ops", name: "Ops", parentId: null },
  ],
  assets: [
    { id: "ent-order", name: "Order", description: null, kind: "entity", domainId: "dom-sales" },
    { id: "ch-sync", name: "Order Sync", description: null, kind: "channel", domainId: "dom-ops" },
    { id: "ent-invoice", name: "Invoice", description: null, kind: "entity", domainId: "dom-sales" },
  ],
  edges: [
    { id: '["ent-order","reference","ent-invoice"]', source: "ent-order", target: "ent-invoice", kind: "reference" },
    { id: '["ch-sync","write","ent-order"]', source: "ch-sync", target: "ent-order", kind: "write" },
  ],
};

function makeScene(reducedMotion = true): AtlasSceneInput {
  const layout = layoutAtlas(sampleData.domains, sampleData.assets, sampleData.edges);
  const palettes = buildRootAtlasPalettes(sampleData.domains, "light");
  return {
    layout,
    assets: sampleData.assets,
    edges: [],
    palettes,
    themeTokens: { ground: "#ffffff", active: "#228be6", rootWash: 0.085, domainWash: 0.065 },
    reducedMotion,
  };
}

describe("AtlasEngine", () => {
  it("projects coordinates, pans, zooms anchored at pointer, and syncs overlay transform", () => {
    const canvas = document.createElement("canvas");
    canvas.getBoundingClientRect = () =>
      ({ left: 0, top: 0, width: ATLAS_WIDTH, height: ATLAS_HEIGHT, right: ATLAS_WIDTH, bottom: ATLAS_HEIGHT, x: 0, y: 0, toJSON: () => ({}) }) as DOMRect;
    const overlay = document.createElement("div");
    const onZoomChange = vi.fn();

    const engine = new AtlasEngine({ canvas, overlayEl: overlay, onZoomChange });
    engine.setViewport(ATLAS_WIDTH, ATLAS_HEIGHT, 2);
    engine.setScene(makeScene(true));

    expect(engine.hasGpu).toBe(false);
    expect(overlay.style.transform).toContain("scale(1.00000)");

    engine.zoomBy(2, { x: 300, y: 200 });
    expect(onZoomChange).toHaveBeenCalledWith(2);
    const pt = engine.screenToAtlas(300, 200);
    expect(pt.x).toBeCloseTo(300, 1);
    expect(pt.y).toBeCloseTo(200, 1);

    engine.panBy(100, -50);
    const afterPan = engine.screenToAtlas(400, 150);
    expect(afterPan.x).toBeCloseTo(300, 1);
    expect(afterPan.y).toBeCloseTo(200, 1);

    engine.fitView(false);
    expect(engine.getCameraSnapshot().zoom).toBe(1);
    engine.dispose();
  });

  it("picks visible assets via spatial index and domain contours via point-in-polygon", () => {
    const canvas = document.createElement("canvas");
    canvas.getBoundingClientRect = () =>
      ({ left: 0, top: 0, width: ATLAS_WIDTH, height: ATLAS_HEIGHT, right: ATLAS_WIDTH, bottom: ATLAS_HEIGHT, x: 0, y: 0, toJSON: () => ({}) }) as DOMRect;

    const surfaceMock: GpuSurface = {
      isGpu: true,
      setScene: vi.fn(),
      setHighlight: vi.fn(),
      resize: vi.fn(),
      draw: vi.fn(),
      dispose: vi.fn(),
    };

    const scene = makeScene(true);
    const engine = new AtlasEngine({ canvas, surfaceFactory: () => surfaceMock });
    engine.setViewport(ATLAS_WIDTH, ATLAS_HEIGHT, 1);
    engine.setScene(scene);

    const orderPt = scene.layout.points.get("ent-order")!;
    expect(engine.hitTest(orderPt.x, orderPt.y)).toEqual({ kind: "asset", id: "ent-order" });

    // Hide ent-order via visibleAssetIds -> hitTest falls through to its domain contour
    engine.setHighlight({
      visibleAssetIds: new Set(["ch-sync"]),
      litAssetIds: null,
      hoveredAssetId: null,
      spotlightAssetId: null,
      hoveredDomainKey: null,
      currentDomainId: null,
      ancestorDomainIds: new Set(),
      visibleEdgeIds: null,
      primaryEdgeIds: null,
      hasActiveNeighborhood: false,
    });
    expect(engine.hitTest(orderPt.x, orderPt.y)).toEqual({ kind: "domain", key: "dom-sales" });
    expect(surfaceMock.setHighlight).toHaveBeenCalledTimes(1);

    engine.dispose();
    expect(surfaceMock.dispose).toHaveBeenCalledTimes(1);
  });
});
