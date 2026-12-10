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
    { id: "ent-order", name: "Order", description: null, kind: "entity", domainId: "dom-sales", status: "serving", calls7d: 0, rowEstimate: null, runs7d: 0, rowsWritten7d: 0 },
    { id: "ch-sync", name: "Order Sync", description: null, kind: "channel", domainId: "dom-ops", status: "active", calls7d: 0, rowEstimate: null, runs7d: 0, rowsWritten7d: 0 },
    { id: "ent-invoice", name: "Invoice", description: null, kind: "entity", domainId: "dom-sales", status: "serving", calls7d: 0, rowEstimate: null, runs7d: 0, rowsWritten7d: 0 },
  ],
  edges: [
    { id: '["ent-order","reference","ent-invoice"]', source: "ent-order", target: "ent-invoice", kind: "reference", attributes: ["InvoiceId"] },
    { id: '["ch-sync","write","ent-order"]', source: "ch-sync", target: "ent-order", kind: "write", attributes: [] },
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
    lensMetrics: new Map(),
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

  it("picks a cubic edge inside the screen tolerance and ignores hidden edges", () => {
    const canvas = document.createElement("canvas");
    canvas.getBoundingClientRect = () =>
      ({ left: 0, top: 0, width: ATLAS_WIDTH, height: ATLAS_HEIGHT, right: ATLAS_WIDTH, bottom: ATLAS_HEIGHT, x: 0, y: 0, toJSON: () => ({}) }) as DOMRect;

    const scene = makeScene(true);
    const curve = {
      edge: sampleData.edges[0],
      p0: { x: 20, y: 20 },
      c1: { x: 80, y: 20 },
      c2: { x: 140, y: 20 },
      p3: { x: 200, y: 20 },
      bounds: { left: 20, right: 200, top: 20, bottom: 20 },
      stroke: "#4338ca",
      crossDomain: false,
    };
    const nearestAsset = Math.min(...[...scene.layout.points.values()].map(point => Math.hypot(point.x - 110, point.y - 24)));
    expect(nearestAsset).toBeGreaterThan(30);
    scene.edges = [curve];

    const engine = new AtlasEngine({ canvas });
    engine.setViewport(ATLAS_WIDTH, ATLAS_HEIGHT, 1);
    engine.setScene(scene);
    expect(engine.hitTest(110, 24)).toEqual({ kind: "edge", id: curve.edge.id });

    engine.setHighlight({
      visibleAssetIds: null,
      litAssetIds: null,
      hoveredAssetId: null,
      spotlightAssetId: null,
      hoveredDomainKey: null,
      currentDomainId: null,
      ancestorDomainIds: new Set(),
      visibleEdgeIds: new Set(),
      primaryEdgeIds: null,
      hasActiveNeighborhood: false,
    });
    expect(engine.hitTest(110, 24)?.kind).not.toBe("edge");
    engine.dispose();
  });

  it("animates relation flow when primary edges are set", () => {
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
      frames.push(cb);
      return frames.length;
    });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());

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
    const scene = makeScene(false);
    const curve = {
      edge: sampleData.edges[1],
      p0: { x: 20, y: 40 },
      c1: { x: 80, y: 40 },
      c2: { x: 140, y: 40 },
      p3: { x: 200, y: 40 },
      bounds: { left: 20, right: 200, top: 40, bottom: 40 },
      stroke: "#0f766e",
      crossDomain: false,
    };
    scene.edges = [curve];

    const engine = new AtlasEngine({ canvas, surfaceFactory: () => surfaceMock });
    engine.setViewport(ATLAS_WIDTH, ATLAS_HEIGHT, 1);
    engine.setScene(scene);

    const flush = () => {
      const pending = frames.splice(0);
      for (const cb of pending) cb(performance.now());
    };
    flush();

    const highlight = {
      visibleAssetIds: null,
      litAssetIds: null,
      hoveredAssetId: null,
      spotlightAssetId: null,
      hoveredDomainKey: null,
      currentDomainId: null,
      ancestorDomainIds: new Set<string>(),
      visibleEdgeIds: null,
      primaryEdgeIds: new Set([curve.edge.id]),
      hasActiveNeighborhood: true,
    };

    surfaceMock.draw.mockClear();
    engine.setHighlight(highlight);
    flush();
    expect(surfaceMock.draw.mock.calls.at(-1)?.[2]).toBe(true);

    surfaceMock.draw.mockClear();
    engine.setHighlight({ ...highlight, primaryEdgeIds: null });
    flush();
    expect(surfaceMock.draw.mock.calls.at(-1)?.[2]).toBe(false);

    engine.dispose();
    vi.unstubAllGlobals();
  });
});
