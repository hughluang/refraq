import { describe, expect, it } from "vitest";

import type { DomainGraph, GraphNode } from "./domainGraph";
import { layoutDomainGraph, type GraphLayoutResult } from "./domainGraphLayout";

function entity(id: string, parentId: string | null, inDomain = true): GraphNode {
  return {
    kind: "entity",
    id,
    name: id,
    tableName: id,
    description: "",
    status: "serving",
    inDomain,
    domainName: inDomain ? "Home" : "Other",
    parentId,
    dimmed: false,
    failing: false,
  };
}

function originOf(parentId: string | null, layout: GraphLayoutResult): { x: number; y: number } {
  if (!parentId) return { x: 0, y: 0 };
  const box = layout.regions.get(parentId);
  if (!box) return { x: 0, y: 0 };
  const parent = originOf(box.parentId, layout);
  return { x: parent.x + box.x, y: parent.y + box.y };
}

function absoluteBoxes(layout: GraphLayoutResult) {
  const boxes = [];
  for (const box of [...layout.regions.values(), ...layout.nodes.values()]) {
    const origin = originOf(box.parentId, layout);
    boxes.push({
      id: box.id,
      x: origin.x + box.x,
      y: origin.y + box.y,
      w: box.width,
      h: box.height,
    });
  }
  return boxes;
}

function isAncestor(ancestorId: string, parentId: string | null, layout: GraphLayoutResult): boolean {
  let current = parentId;
  while (current) {
    if (current === ancestorId) return true;
    current = layout.regions.get(current)?.parentId ?? null;
  }
  return false;
}

function absoluteBox(id: string, layout: GraphLayoutResult) {
  return absoluteBoxes(layout).find((box) => box.id === id);
}

function contains(outer: { x: number; y: number; w: number; h: number }, inner: { x: number; y: number; w: number; h: number }) {
  return (
    inner.x >= outer.x - 0.5 &&
    inner.y >= outer.y - 0.5 &&
    inner.x + inner.w <= outer.x + outer.w + 0.5 &&
    inner.y + inner.h <= outer.y + outer.h + 0.5
  );
}

function distanceToBox(
  point: { x: number; y: number },
  box: { x: number; y: number; w: number; h: number },
) {
  const dx = point.x < box.x ? box.x - point.x : point.x > box.x + box.w ? point.x - (box.x + box.w) : 0;
  const dy = point.y < box.y ? box.y - point.y : point.y > box.y + box.h ? point.y - (box.y + box.h) : 0;
  return Math.hypot(dx, dy);
}

function siblingOverlaps(layout: GraphLayoutResult) {
  const boxes = absoluteBoxes(layout);
  const byId = new Map([...layout.regions.values(), ...layout.nodes.values()].map((b) => [b.id, b]));
  let count = 0;
  for (let i = 0; i < boxes.length; i += 1) {
    for (let j = i + 1; j < boxes.length; j += 1) {
      const a = boxes[i];
      const b = boxes[j];
      const aParent = byId.get(a.id)?.parentId ?? null;
      const bParent = byId.get(b.id)?.parentId ?? null;
      if (isAncestor(a.id, bParent, layout) || isAncestor(b.id, aParent, layout)) continue;
      if (a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h) count += 1;
    }
  }
  return count;
}

describe("layoutDomainGraph", () => {
  it("keeps an outside node off its region and repeats the same positions", async () => {
    const graph: DomainGraph = {
      regions: [{ id: "reg", name: "Org", parentId: null }],
      nodes: [
        entity("inside-a", "reg"),
        entity("inside-b", "reg"),
        entity("outside-a", null, false),
        entity("outside-b", null, false),
      ],
      edges: [
        { id: "e1", kind: "reference", source: "inside-a", target: "inside-b", attributes: [] },
        { id: "e2", kind: "reference", source: "inside-a", target: "outside-a", attributes: [] },
        { id: "e3", kind: "reference", source: "inside-b", target: "outside-b", attributes: [] },
      ],
      neighbors: new Map(),
    };

    const first = await layoutDomainGraph(graph);
    const second = await layoutDomainGraph(graph);

    expect(siblingOverlaps(first)).toBe(0);
    expect(absoluteBoxes(second)).toEqual(absoluteBoxes(first));
    expect([...second.edges.values()]).toEqual([...first.edges.values()]);
  });

  it("keeps nested regions inside their parents and routes every edge", async () => {
    const graph: DomainGraph = {
      regions: [
        { id: "parent", name: "Parent", parentId: null },
        { id: "child", name: "Child", parentId: "parent" },
        { id: "empty", name: "Empty", parentId: null },
      ],
      nodes: [
        entity("deep", "child"),
        entity("sibling", "parent"),
        entity("outside", null, false),
      ],
      edges: [
        { id: "cross", kind: "reference", source: "deep", target: "outside", attributes: ["Order"] },
        { id: "inner", kind: "flow", source: "sibling", target: "deep", attributes: [] },
        { id: "self", kind: "reference", source: "sibling", target: "sibling", attributes: ["Parent"] },
      ],
      neighbors: new Map(),
    };

    const layout = await layoutDomainGraph(graph);
    const parent = absoluteBox("parent", layout)!;
    const child = absoluteBox("child", layout)!;
    const deep = absoluteBox("deep", layout)!;
    const sibling = absoluteBox("sibling", layout)!;
    const outside = absoluteBox("outside", layout)!;
    const empty = layout.regions.get("empty")!;

    expect(siblingOverlaps(layout)).toBe(0);
    expect(contains(parent, child)).toBe(true);
    expect(contains(child, deep)).toBe(true);
    expect(contains(parent, sibling)).toBe(true);
    expect(contains(parent, outside)).toBe(false);
    expect(empty.width).toBeGreaterThanOrEqual(220);
    expect(empty.height).toBeGreaterThanOrEqual(120);

    for (const edgeId of ["cross", "inner", "self"]) {
      const points = layout.edges.get(edgeId);
      expect(points && points.length >= 2).toBe(true);
      for (const point of points ?? []) {
        expect(Number.isFinite(point.x)).toBe(true);
        expect(Number.isFinite(point.y)).toBe(true);
      }
    }

    const cross = layout.edges.get("cross")!;
    const source = graph.edges.find((edge) => edge.id === "cross")!;
    expect(distanceToBox(cross[0], absoluteBox(source.source, layout)!)).toBeLessThan(2);
    expect(distanceToBox(cross[cross.length - 1], absoluteBox(source.target, layout)!)).toBeLessThan(2);
  });
});
