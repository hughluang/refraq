import { describe, expect, it } from "vitest";

import {
  layoutNodePorts,
  parentsFirst,
} from "@/features/channels/definitions/portLayout";

describe("layoutNodePorts", () => {
  it("keeps a single main handle unlabelled on its side", () => {
    const laid = layoutNodePorts([{ port: "main" }], [{ port: "main" }]);
    expect(laid.inputs).toEqual([
      { port: "main", position: "left", top: "50%", labelled: false, inset: false },
    ]);
    expect(laid.outputs).toEqual([
      { port: "main", position: "right", top: "50%", labelled: false, inset: false },
    ]);
  });

  it("places main and error on the right, labelled and evenly spaced", () => {
    const laid = layoutNodePorts(
      [{ port: "main" }],
      [{ port: "main" }, { port: "error" }],
    );
    expect(laid.outputs.map((port) => [port.port, port.top, port.labelled, port.inset])).toEqual([
      ["main", `${(1 / 3) * 100}%`, true, false],
      ["error", `${(2 / 3) * 100}%`, true, false],
    ]);
  });

  it("labels both If outputs and spaces them evenly", () => {
    const laid = layoutNodePorts(
      [{ port: "main" }],
      [{ port: "true" }, { port: "false" }],
    );
    expect(laid.outputs.map((port) => [port.port, port.top, port.labelled, port.inset])).toEqual([
      ["true", `${(1 / 3) * 100}%`, true, false],
      ["false", `${(2 / 3) * 100}%`, true, false],
    ]);
  });

  it("drops the loop input instead of placing it on the bottom", () => {
    const laid = layoutNodePorts(
      [{ port: "main" }, { port: "loop" }],
      [{ port: "main" }],
    );
    expect(laid.inputs.map((port) => [port.port, port.position])).toEqual([["main", "left"]]);
    expect(laid.outputs.map((port) => port.position)).toEqual(["right"]);
  });

  it("places For each inset on the left of the frame facing right, and done on the right", () => {
    const laid = layoutNodePorts(
      [{ port: "main" }, { port: "loop" }],
      [{ port: "each" }, { port: "done" }],
      { frame: true },
    );
    expect(laid.inputs.map((port) => [port.port, port.position, port.inset, port.labelled])).toEqual([
      ["main", "left", false, false],
    ]);
    expect(laid.outputs.map((port) => [port.port, port.position, port.inset, port.labelled])).toEqual([
      ["each", "right", true, true],
      ["done", "right", false, true],
    ]);
  });
});

const CATALOG = new Map<string, ContainerDeclaration | null>([
  ["lab.frame", { round_templates: [] }],
  ["volume.batch_read", { round_templates: [] }],
  ["volume.for", null],
  ["read.sql", null],
]);

function declared(nodeType: string): ContainerDeclaration | null {
  return CATALOG.get(nodeType) ?? null;
}

describe("parentsFirst", () => {
  it("lists an outer For before the nested frame and its body", () => {
    const ordered = parentsFirst([
      { id: "body", parentId: "inner" },
      { id: "after" },
      { id: "inner", parentId: "outer" },
      { id: "outer" },
    ]);
    expect(ordered.map((node) => node.id)).toEqual(["after", "outer", "inner", "body"]);
  });
});
