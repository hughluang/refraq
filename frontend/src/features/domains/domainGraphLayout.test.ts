import { describe, expect, it } from "vitest";

import type { DomainGraph, GraphNode } from "./domainGraph";
import { layoutDomainGraph, type GraphLayoutResult } from "./domainGraphLayout";

function entity(id: string, inDomain = true): GraphNode {
  return {
    kind: "entity",
    id,
    name: id,
    tableName: id,
    description: "",
    status: "serving",
    inDomain,
    domainId: inDomain ? "dom-home" : "dom-other",
    domainName: inDomain ? "Home" : "Other",
    dimmed: false,
    failing: false,
  };
}

function overlaps(layout: GraphLayoutResult): number {
  const boxes = Array.from(layout.nodes.values());
  let count = 0;
  for (let i = 0; i < boxes.length; i += 1) {
    for (let j = i + 1; j < boxes.length; j += 1) {
      const a = boxes[i];
      const b = boxes[j];
      if (
        a.x < b.x + b.width &&
        b.x < a.x + a.width &&
        a.y < b.y + b.height &&
        b.y < a.y + a.height
      ) {
        count += 1;
      }
    }
  }
  return count;
}

describe("layoutDomainGraph", () => {
  it("places nodes deterministically with zero overlaps", async () => {
    const graph: DomainGraph = {
      rootDomainId: "dom-home",
      nodes: [
        entity("a"),
        entity("b"),
        entity("c", false),
        entity("d", false),
      ],
      edges: [
        {
          id: "e1",
          kind: "entity_reference",
          source: "a",
          target: "b",
          attributes: [],
        },
        {
          id: "e2",
          kind: "entity_reference",
          source: "a",
          target: "c",
          attributes: [],
        },
        {
          id: "e3",
          kind: "entity_reference",
          source: "b",
          target: "d",
          attributes: [],
        },
      ],
      neighbors: new Map(),
    };

    const first = await layoutDomainGraph(graph);
    const second = await layoutDomainGraph(graph);

    expect(overlaps(first)).toBe(0);
    expect([...second.nodes.entries()]).toEqual([...first.nodes.entries()]);
    expect([...second.edges.entries()]).toEqual([...first.edges.entries()]);
  });

  it("handles cycles and self-references cleanly", async () => {
    const graph: DomainGraph = {
      rootDomainId: "dom-home",
      nodes: [entity("n1"), entity("n2"), entity("n3")],
      edges: [
        {
          id: "c1",
          kind: "entity_reference",
          source: "n1",
          target: "n2",
          attributes: ["a"],
        },
        {
          id: "c2",
          kind: "entity_reference",
          source: "n2",
          target: "n3",
          attributes: ["b"],
        },
        {
          id: "c3",
          kind: "entity_reference",
          source: "n3",
          target: "n1",
          attributes: ["c"],
        },
        {
          id: "self",
          kind: "entity_reference",
          source: "n1",
          target: "n1",
          attributes: ["parent"],
        },
      ],
      neighbors: new Map(),
    };

    const layout = await layoutDomainGraph(graph);
    expect(overlaps(layout)).toBe(0);
    expect(layout.nodes.size).toBe(3);
    for (const edgeId of ["c1", "c2", "c3", "self"]) {
      const points = layout.edges.get(edgeId);
      expect(points && points.length >= 2).toBe(true);
    }
  });
});
