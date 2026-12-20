import { describe, expect, it } from "vitest";
import { canvasLayoutNode } from "./canvasLayout";
import type { NodeTypeSpec } from "./types";
describe("canvasLayoutNode", () => {
  it("uses measured visible ports and does not feed old frame dimensions back as minima", () => {
    const data = { executionOrder: 7, trigger: false, container: null, onError: "stop" } as const;
    const spec = {
      inputs: [{ port: "main" }, { port: "loop" }],
      outputs: [{ port: "main" }, { port: "error" }],
    } as NodeTypeSpec;
    const leaf = {
      id: "leaf",
      position: { x: 0, y: 0 },
      data,
      measured: { width: 300, height: 180 },
    };
    const input = canvasLayoutNode(leaf, spec, true);
    expect(input).toMatchObject({ order: 7, trigger: false });
    expect(input.inputs).toEqual([{ port: "main", offset: { x: 0, y: 90 } }]);
    expect(input.outputs?.[0].offset?.y).toBeCloseTo(60);
    expect(input.outputs?.[1].offset?.y).toBeCloseTo(120);
    expect(canvasLayoutNode(leaf, spec, false).outputs).toEqual([
      { port: "main", offset: { x: 300, y: 90 } },
    ]);
    const frame = canvasLayoutNode(
      {
        ...leaf,
        data: { ...data, container: { round_templates: [] } },
        measured: { width: 50000, height: 50000 },
      },
      spec,
      false,
      100,
    );
    expect(frame.width).toBeUndefined();
    expect(frame.height).toBeUndefined();
    expect(frame.headerHeight).toBe(100);
  });
});
