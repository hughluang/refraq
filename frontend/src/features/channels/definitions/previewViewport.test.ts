import { describe, expect, it } from "vitest";
import type { LayoutPlacement } from "./graphLayout";
import type { Edit } from "./graphEdit";
import { previewViewport } from "./previewViewport";

const base = { x: 0, y: 0, zoom: 1 };
const noFrames = new Set<string>();
const pane = { x: 0, y: 0, width: 800, height: 400 };
const box = (x: number, y: number, parentId?: string): LayoutPlacement => ({
  position: { x, y },
  width: 208,
  height: 59,
  parentId,
});
const link = (source: string, target: string, port = "main") => ({
  id: source + target,
  source: { node_id: source, port },
  target: { node_id: target, port: "main" },
});
const place: Edit = {
  kind: "place",
  node: {
    id: "new",
    type: "step",
    name: "New",
    ref: "new",
    execution_order: 1,
    config: {},
    retry: null,
    on_error: "stop",
  },
  at: { kind: "port", source: { node_id: "a", port: "main" } },
};
const layout = new Map([
  ["a", box(20, 100)],
  ["new", box(300, 100)],
  ["far", box(5000, 5000)],
]);
const edges = [link("a", "new")];

describe("drag preview viewport", () => {
  it("ignores unrelated fragments and preserves an already visible landing", () => {
    const view = { x: 70, y: -20, zoom: 0.75 };
    expect(previewViewport(view, pane, [], layout, edges, place, 0.25, noFrames)).toEqual(view);
  });

  it("pans just enough for a picker item appended to a chain or parallel branches", () => {
    const chain = new Map([
      ["a", box(560, 100)],
      ["new", box(840, 100)],
    ]);
    expect(previewViewport(base, pane, [], chain, edges, place, 0.25, noFrames)).toEqual({
      ...base,
      x: -253,
    });
    const branches = new Map([
      ["a", box(20, 214)],
      ["new", box(300, 428)],
    ]);
    expect(previewViewport(base, pane, [], branches, edges, place, 0.25, noFrames)).toEqual({
      ...base,
      y: -92,
    });
  });

  it("includes a reordered sibling and rank within nested parent coordinates", () => {
    const nested = new Map([
      ["outer", box(600, 400)],
      ["inner", box(200, 100, "outer")],
      ["a", box(100, 40, "inner")],
      ["new", box(100, 160, "inner")],
      ["b", box(100, 280, "inner")],
    ]);
    const edit: Edit = { kind: "order", id: "new", to: "b" };
    const view = previewViewport(
      base,
      pane,
      [],
      nested,
      [link("inner", "new", "each")],
      edit,
      0.25,
      new Set(["outer", "inner"]),
    );
    expect(view).toEqual({ x: -313, y: -444, zoom: 1 });
    const shifted = previewViewport(
      { ...base, x: -1000, y: -800 },
      pane,
      [],
      nested,
      [],
      edit,
      0.25,
      new Set(["outer", "inner"]),
    );
    expect(shifted).toEqual({ x: -895, y: -648, zoom: 1 });
  });

  it("keeps the Done boundary visible without fitting a distant frame interior", () => {
    const frame = new Map([
      ["a", { ...box(-1500, -400), width: 1600, height: 1000 }],
      ["new", box(200, 100)],
    ]);
    const view = previewViewport(
      base,
      pane,
      [],
      frame,
      [link("a", "new", "done")],
      place,
      0.25,
      new Set(["a"]),
    );
    expect(view).toEqual(base);
  });

  it("fits both ends of an insertion and respects the minimum scale", () => {
    const edit: Edit = { ...place, at: { kind: "edge", id: "ab" } };
    const inserted = new Map([...layout, ["b", box(580, 100)] as const]);
    const links = [...edges, link("new", "b")];
    const view = previewViewport(base, { ...pane, width: 500 }, [], inserted, links, edit, 0.25, noFrames);
    expect(view.zoom).toBeCloseTo(500 / 778);
    expect(view.x + 15 * view.zoom).toBeCloseTo(0);
    expect(view.x + 793 * view.zoom).toBeCloseTo(500);
    const tiny = previewViewport(base, { ...pane, width: 100 }, [], inserted, links, edit, 0.25, noFrames);
    expect(tiny.zoom).toBe(0.25);
    expect(tiny.x + 295 * tiny.zoom).toBeGreaterThanOrEqual(0);
    expect(tiny.x + 513 * tiny.zoom).toBeLessThanOrEqual(100);
  });

  it("keeps the preview clear of overlapping bottom panels", () => {
    const panels = [
      { x: 0, y: 360, width: 300, height: 30 },
      { x: 600, y: 240, width: 200, height: 160 },
    ];
    const view = { ...base, y: 230 };
    expect(previewViewport(view, pane, panels, layout, edges, place, 0.25, noFrames).y).toBe(196);
    expect(previewViewport({ ...view, x: 250 }, pane, panels, layout, edges, place, 0.25, noFrames).y).toBe(
      76,
    );
  });
});
