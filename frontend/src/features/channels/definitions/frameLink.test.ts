import { describe, expect, it } from "vitest";

import {
  ancestorIds,
  crossesFrame,
  frameLinkAllowed,
} from "@/features/channels/definitions/frameLink";
import type { ContainerDeclaration } from "@/features/channels/definitions/types";

const CATALOG = new Map<string, ContainerDeclaration | null>([
  ["lab.frame", { round_templates: [] }],
  ["volume.batch_read", { round_templates: [] }],
  ["volume.until", { round_templates: ["until"] }],
  ["volume.for", null],
  ["read.sql", null],
  ["transform.set_fields", null],
]);

function declared(nodeType: string): ContainerDeclaration | null {
  return CATALOG.get(nodeType) ?? null;
}

function member(id: string, nodeType: string, parentId?: string) {
  return { id, container: declared(nodeType), parentId };
}

function edge(id: string, source: string, target: string, sourceHandle: string) {
  return { id, source, target, sourceHandle };
}

const frame = (id: string, parentId?: string) => member(id, "lab.frame", parentId);

describe("crossesFrame", () => {
  it("treats an empty parent as none and allows a For to reach its own child", () => {
    expect(crossesFrame(undefined, undefined, "walk")).toBe(false);
    expect(crossesFrame("", null, "walk")).toBe(false);
    expect(crossesFrame(undefined, "walk", "walk")).toBe(false);
    expect(crossesFrame("walk", undefined, "step")).toBe(true);
    expect(crossesFrame("outer", "inner", "step")).toBe(true);
  });
});

describe("frameLinkAllowed", () => {
  const nodes = [
    frame("outer"),
    frame("inner", "outer"),
    member("body", "read.sql", "outer"),
    member("leaf", "read.sql", "inner"),
    member("after", "read.sql"),
  ];

  it("does not treat volume.for as a frame when the catalog declaration is null", () => {
    const walk = member("walk", "volume.for");
    const step = member("step", "read.sql", "walk");
    expect(walk.container).toBeNull();
    expect(
      frameLinkAllowed([walk, step], { source: "walk", target: "step", sourceHandle: "done" }),
    ).toBe(null);
  });

  it("treats Until as a frame with the same each and done rules", () => {
    const hold = member("hold", "volume.until");
    const step = member("step", "transform.set_fields", "hold");
    const after = member("after", "transform.set_fields");
    const members = [hold, step, after];
    expect(
      frameLinkAllowed(members, { source: "hold", target: "step", sourceHandle: "each" }),
    ).toBe(null);
    expect(
      frameLinkAllowed(members, { source: "hold", target: "after", sourceHandle: "each" }),
    ).toBe("each connects only to a direct child of this container");
    expect(
      frameLinkAllowed(members, { source: "hold", target: "after", sourceHandle: "done" }),
    ).toBe(null);
    expect(
      frameLinkAllowed(members, { source: "hold", target: "step", sourceHandle: "done" }),
    ).toBe("A container frame is entered only from each");
    expect(
      frameLinkAllowed(members, { source: "step", target: "after", sourceHandle: "main" }),
    ).toBe("Edge crosses a container frame");
  });

  it("treats Batch Read as a container, not a For-only type compare", () => {
    const batch = member("batch", "volume.batch_read");
    const nested = member("inner", "lab.frame", "batch");
    const step = member("step", "read.sql", "batch");
    const after = member("after", "read.sql");
    const members = [batch, nested, step, after];
    expect(
      frameLinkAllowed(members, { source: "batch", target: "step", sourceHandle: "each" }),
    ).toBe(null);
    expect(
      frameLinkAllowed(members, { source: "batch", target: "after", sourceHandle: "each" }),
    ).toBe("each connects only to a direct child of this container");
    expect(
      frameLinkAllowed(members, { source: "batch", target: "after", sourceHandle: "done" }),
    ).toBe(null);
    expect(
      frameLinkAllowed(members, { source: "batch", target: "step", sourceHandle: "done" }),
    ).toBe("A container frame is entered only from each");
  });

  it("allows each only onto a direct child and rejects every other way across a frame", () => {
    expect(frameLinkAllowed(nodes, { source: "inner", target: "leaf", sourceHandle: "each" })).toBe(
      null,
    );
    expect(frameLinkAllowed(nodes, { source: "inner", target: "body", sourceHandle: "each" })).toBe(
      "each connects only to a direct child of this container",
    );
    expect(frameLinkAllowed(nodes, { source: "inner", target: "leaf", sourceHandle: "done" })).toBe(
      "A container frame is entered only from each",
    );
    expect(frameLinkAllowed(nodes, { source: "inner", target: "body", sourceHandle: "done" })).toBe(
      null,
    );
    expect(frameLinkAllowed(nodes, { source: "body", target: "inner", sourceHandle: "main" })).toBe(
      null,
    );
    expect(frameLinkAllowed(nodes, { source: "body", target: "leaf", sourceHandle: "main" })).toBe(
      "Edge crosses a container frame",
    );
    expect(frameLinkAllowed(nodes, { source: "leaf", target: "inner", sourceHandle: "main" })).toBe(
      "Edge crosses a container frame",
    );
    expect(
      frameLinkAllowed(nodes, { source: "after", target: "outer", sourceHandle: "main" }),
    ).toBe(null);
  });
});

describe("ancestorIds", () => {
  const nodes = [
    member("trigger", "trigger.manual"),
    frame("loop"),
    member("body", "read.sql", "loop"),
    member("later", "read.sql", "loop"),
    member("after", "read.sql"),
  ];
  const edges = [
    edge("to-loop", "trigger", "loop", "main"),
    edge("each", "loop", "body", "each"),
    edge("next", "body", "later", "main"),
    edge("back", "body", "loop", "main"),
    edge("done", "loop", "after", "done"),
    edge("leak", "later", "after", "main"),
  ];

  it("includes the For and its upstream inside the body and stops at the frame", () => {
    expect([...ancestorIds("body", edges, nodes)].sort()).toEqual(["loop", "trigger"]);
    expect([...ancestorIds("later", edges, nodes)].sort()).toEqual(["body", "loop", "trigger"]);
    expect([...ancestorIds("after", edges, nodes)].sort()).toEqual(["loop", "trigger"]);
  });
});
