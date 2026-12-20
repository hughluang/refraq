import { describe, expect, it } from "vitest";
import { appendNodes, branches, linkProblem, planEdit } from "./graphEdit";
import { layoutGraph } from "./graphLayout";
import { snap } from "./magneticTargets";
import { EMPTY_GRAPH, type Graph, type GraphNode, type NodeTypeSpec } from "./types";

const port = (port: string) => ({ port, description: "" });
const spec = (type: string, outputs: string[]): NodeTypeSpec => ({
  type,
  outputs: outputs.map(port),
  inputs: type === "start" ? [] : [port("main")],
  container: type === "loop" ? { round_templates: [] } : null,
  trigger: type === "start",
  label: type,
  family: type,
  summary: type,
  description: type,
  permission: null,
  config_schema: {},
});
const catalog = [
  spec("start", ["main"]),
  spec("step", ["main", "error"]),
  spec("if", ["true", "false"]),
  spec("loop", ["each", "done"]),
];
const node = (id: string, execution_order: number, type = "step"): GraphNode => ({
  id,
  type,
  name: id,
  ref: id,
  execution_order,
  retry: null,
  on_error: "stop",
  config: {},
});
const end = (node_id: string, port = "main") => ({ node_id, port });
const edge = (from: string, to: string, port = "main") => ({
  id: from + to,
  source: end(from, port),
  target: end(to),
});
const [a, b, c, d] = [node("a", 0, "start"), node("b", 1), node("c", 2), node("d", 3)];
const chain: Graph = {
  ...EMPTY_GRAPH,
  nodes: [a, b, c, d],
  edges: [edge("a", "b"), edge("b", "c"), edge("c", "d")],
};
const fan = { ...chain, edges: [edge("a", "b"), edge("a", "c"), edge("b", "d")] };
const links = (g: Graph) => g.edges.map((e) => e.source.node_id + e.target.node_id).sort();
describe("structural edits", () => {
  it("bridges and inserts as a single edit, preserving the source", () => {
    const result = planEdit(chain, catalog, {
      kind: "place",
      node: b,
      at: { kind: "edge", id: "cd" },
    })!;
    expect(links(result.graph)).toEqual(["ac", "bd", "cb"]);
    expect(links(chain)).toEqual(["ab", "bc", "cd"]);
    expect(links(planEdit(chain, catalog, { kind: "delete", ids: ["b"] })!.graph)).toEqual([
      "ac",
      "cd",
    ]);
  });
  it("preserves the entry slot and changes priority on explicit reorder only", () => {
    const next = planEdit(fan, catalog, {
      kind: "place",
      node: node("x", 99),
      at: { kind: "edge", id: "ab" },
    })!.graph;
    expect(
      branches(next)
        .get("c")
        ?.map((n) => n.id),
    ).toEqual(["x", "c"]);
    const swapped = planEdit(next, catalog, { kind: "order", id: "c", to: "x" })!.graph;
    expect(swapped.edges).toEqual(next.edges);
    expect(
      branches(swapped)
        .get("c")
        ?.map((n) => n.id),
    ).toEqual(["c", "x"]);
    expect(
      branches(planEdit(next, catalog, { kind: "delete", ids: ["x"] })!.graph)
        .get("c")
        ?.map((n) => n.id),
    ).toEqual(["b", "c"]);
  });
  it("requires an explicit output at a conditional", () => {
    const edit = {
      kind: "place",
      node: node("if", 0, "if"),
      at: { kind: "edge", id: "ab" },
    } as const;
    expect(planEdit(chain, catalog, edit)?.choices).toEqual(["true", "false"]);
    expect(
      planEdit(chain, catalog, { ...edit, output: "false" })?.graph.edges.at(-1)?.source.port,
    ).toBe("false");
  });
  it("refuses cycles, duplicate edges and ambiguous moves", () => {
    expect(linkProblem(chain, catalog, end("c"), end("b"))).toBe("problems.CHANNEL_GRAPH_CYCLE");
    expect(linkProblem(chain, catalog, end("b"), end("c"))).toBe(
      "problems.CHANNEL_PORT_TYPE_MISMATCH",
    );
    const join = { ...fan, edges: [...fan.edges, edge("c", "d")] };
    expect(
      planEdit(join, catalog, { kind: "place", node: d, at: { kind: "port", source: end("a") } }),
    ).toBeNull();
    expect(
      planEdit(join, catalog, { kind: "place", node: b, at: { kind: "edge", id: "ac" } }),
    ).toBeNull();
    expect(planEdit(join, catalog, { kind: "delete", ids: ["b"] })?.confirm).toBe("disconnect");
  });
  it("confirms each/done moves and recursive removal", () => {
    const graph = {
      ...chain,
      nodes: [a, node("loop", 1, "loop"), b],
      edges: [edge("a", "loop"), edge("loop", "b", "done")],
    };
    const inside = planEdit(graph, catalog, {
      kind: "place",
      node: b,
      at: { kind: "port", source: end("loop", "each") },
    })!;
    expect(inside.confirm).toBe("scope");
    expect(inside.graph.nodes.at(-1)?.parent).toBe("loop");
    expect(inside.graph.edges.at(-1)?.source.port).toBe("each");
    expect(linkProblem(inside.graph, catalog, end("a"), end("b"))).toBe(
      "problems.CHANNEL_LOOP_BODY_INVALID.cross",
    );
    const remove = planEdit(inside.graph, catalog, { kind: "delete", ids: ["loop"] })!;
    expect(remove).toMatchObject({ confirm: "group", count: 2, graph: { nodes: [a], edges: [] } });
  });
  it("assigns fresh priorities to pasted fragments even at integer capacity", () => {
    const graph = appendNodes(
      { ...chain, nodes: [a, { ...b, execution_order: Number.MAX_SAFE_INTEGER }] },
      [d, c],
    );
    expect(graph.nodes.map((n) => n.execution_order)).toEqual([0, 1, 3, 2]);
  });
  it("keeps snap distances in screen pixels and prefers explicit handles on ties", () => {
    const wire = {
      x: 20,
      y: 0,
      edit: { kind: "place", node: b, at: { kind: "edge", id: "cd" } },
      label: "edge",
    } as const;
    const handle = {
      x: 0,
      y: 0,
      edit: { kind: "place", node: b, at: { kind: "port", source: end("a") } },
      label: "port",
    } as const;
    expect(snap([wire, handle], { x: 10, y: 0 })).toBe(handle);
    expect(snap([wire, handle], { x: 20, y: 0 })).toBe(wire);
    expect(snap([wire, handle], { x: 45, y: 0 })).toBeUndefined();
    const card = { left: -200, right: 0, top: -40, bottom: 40 };
    const destination = { ...handle, card };
    expect(snap([destination], { x: -100, y: 0 })).toBe(destination);
    expect(snap([destination], { x: -100, y: 50 })).toBeUndefined();
    const sibling = { ...destination, edit: { kind: "order", id: "b", to: "c" } } as const;
    expect(snap([sibling], { x: -100, y: 0 })).toBe(sibling);
  });
  it("lays out unequal branches in priority order with disconnected nodes below", async () => {
    const edges = [edge("a", "b"), edge("a", "z"), edge("z", "c"), edge("c", "d"), edge("b", "d")];
    const nodes = ["a", "z", "b", "c", "d", "pending"].map((id, order) => ({
      id,
      order,
      trigger: id === "a",
      inputs: [port("main")],
      outputs: [port("main")],
    }));
    const first = await layoutGraph({ nodes, edges });
    const at = (id: string) => first.get(id)!;
    expect(at("z").position.y).toBeLessThan(at("b").position.y);
    expect(at("b").position.x).toBe(at("z").position.x);
    expect(at("d").position.x).toBeGreaterThan(at("c").position.x);
    expect(at("pending").position.y).toBeGreaterThan(at("b").position.y + at("b").height);
    expect(at("pending").waiting).toBe(true);
    expect(await layoutGraph({ nodes: nodes.reverse(), edges: edges.reverse() })).toEqual(first);
  });
});
