import { describe, expect, it } from "vitest";

import {
  connectionAllowed,
  flowFromGraph,
  graphFromFlow,
  graphKey,
  graphWithoutUnsetIntegers,
  insertableTypes,
  newGraphId,
  outputTargetTypes,
  VALIDATION_PAUSE_MS,
  validationContentKey,
  validationDelay,
  validationResultApplies,
  type ConnectionCatalogItem,
  type FlowNodeShape,
} from "@/features/channels/definitions/graphValidation";
import type { Graph } from "@/features/channels/definitions/types";

const TRIGGERS = new Set(["trigger.manual"]);

function node(id: string, type: string, name = id): Graph["nodes"][number] {
  return {
    id,
    ref: id,
    type,
    name,
    execution_order: 0,
    config: {},
    on_error: "stop",
    retry: null,
  };
}

function edge(
  id: string,
  source: string,
  target: string,
  sourcePort = "main",
  targetPort = "main",
): Graph["edges"][number] {
  return {
    id,
    source: { node_id: source, port: sourcePort },
    target: { node_id: target, port: targetPort },
  };
}

describe("flow conversion", () => {
  it("preserves explicit priorities through conversion", () => {
    const graph: Graph = { nodes: [{ ...node("a", "read.sql"), execution_order: 0 }], edges: [], settings: { run_timeout_sec: null, error_channel_id: null } };
    const flow = flowFromGraph(graph, TRIGGERS);
    const restored = graphFromFlow(flow.nodes, flow.edges, graph.settings, flow.notes);
    expect(restored.nodes[0].execution_order).toBe(0);
    expect(restored).not.toHaveProperty("layout");
  });
  it("round-trips node type, ports, and priority", () => {
    const graph: Graph = {
      nodes: [
        {
          ...node("nd_trigger", "trigger.manual", "Run"),
          config: { entity_id: "ent_1" },
        },
      ],
      edges: [edge("ed_1", "nd_trigger", "nd_read", "error", "main")],
      settings: { run_timeout_sec: 30, error_channel_id: null },
    };
    const flow = flowFromGraph(graph, TRIGGERS);
    const restored = graphFromFlow(
      flow.nodes as FlowNodeShape[],
      flow.edges,
      graph.settings,
    );
    expect(restored.nodes[0]).not.toHaveProperty("position");
    expect(restored.nodes[0]?.config).toEqual({ entity_id: "ent_1" });
    expect(restored.nodes[0]?.type).toBe("trigger.manual");
    expect(restored.edges[0]).toEqual(edge("ed_1", "nd_trigger", "nd_read", "error", "main"));
    expect(restored.settings.run_timeout_sec).toBe(30);
    expect(flow.nodes[0]?.data.trigger).toBe(true);
  });

  it("round-trips notes beside the nodes and omits notes when the graph has none", () => {
    const settings = { run_timeout_sec: null, error_channel_id: null };
    const note = {
      id: "nt_keep",
      position: { x: 8, y: 16 },
      size: { width: 240, height: 120 },
      text: "line one\nline two",
    };
    const graph: Graph = {
      nodes: [node("nd_read", "read.sql", "Read")],
      edges: [edge("ed_1", "nd_read", "nd_missing")],
      settings,
      notes: [note],
    };

    const flow = flowFromGraph(graph, TRIGGERS);
    expect(flow.nodes.map((item) => item.id)).toEqual(["nd_read"]);
    expect(flow.notes).toEqual([
      {
        id: "nt_keep",
        position: { x: 8, y: 16 },
        width: 240,
        height: 120,
        data: { text: "line one\nline two" },
      },
    ]);

    const restored = graphFromFlow(flow.nodes as FlowNodeShape[], flow.edges, settings, flow.notes);
    expect(restored.nodes.map((item) => item.id)).toEqual(["nd_read"]);
    expect(restored.notes).toEqual([note]);
    expect(restored.edges).toEqual(graph.edges);

    const legacy: Graph = {
      nodes: [node("nd_read", "read.sql", "Read")],
      edges: [],
      settings,
    };
    const legacyFlow = flowFromGraph(legacy, TRIGGERS);
    const legacyBack = graphFromFlow(legacyFlow.nodes as FlowNodeShape[], legacyFlow.edges, settings);
    expect(Object.keys(legacyBack).sort()).toEqual(["edges", "nodes", "settings"]);
    const emptied = graphFromFlow(
      legacyFlow.nodes as FlowNodeShape[],
      legacyFlow.edges,
      settings,
      [],
    );
    expect(emptied).not.toHaveProperty("notes");
  });

  it("mints note ids with an nt prefix", () => {
    expect(newGraphId("nt")).toMatch(/^nt_[0-9a-f]{12}$/);
  });

  it("round-trips For parent links without storing a frame size", () => {
    const settings = { run_timeout_sec: null, error_channel_id: null };
    const graph: Graph = {
      nodes: [
        { ...node("nd_body", "read.sql", "Body"), parent: "nd_inner" },
        {
          ...node("nd_inner", "volume.for", "Inner"),
          parent: "nd_outer",
        },
        { ...node("nd_outer", "volume.for", "Outer") },
        { ...node("nd_after", "read.sql", "After") },
      ],
      edges: [],
      settings,
    };

    const flow = flowFromGraph(graph, TRIGGERS);
    expect(flow.nodes.map((item) => item.id)).toEqual([
      "nd_body",
      "nd_inner",
      "nd_outer",
      "nd_after",
    ]);
    expect(flow.nodes.find((item) => item.id === "nd_body")?.parentId).toBe("nd_inner");
    expect(flow.nodes.find((item) => item.id === "nd_inner")?.parentId).toBe("nd_outer");
    expect(flow.nodes.find((item) => item.id === "nd_outer")).not.toHaveProperty("parentId");
    expect(flow.nodes.find((item) => item.id === "nd_after")).not.toHaveProperty("parentId");

    const restored = graphFromFlow(flow.nodes as FlowNodeShape[], flow.edges, settings);
    expect(restored.nodes.map((item) => item.id)).toEqual([
      "nd_body",
      "nd_inner",
      "nd_outer",
      "nd_after",
    ]);
    expect(restored.nodes.find((item) => item.id === "nd_body")).toMatchObject({
      parent: "nd_inner",
    });
    expect(restored.nodes.find((item) => item.id === "nd_inner")).toMatchObject({
      parent: "nd_outer",
    });
    expect(restored.nodes.find((item) => item.id === "nd_outer")).not.toHaveProperty("parent");
    expect(restored.nodes.find((item) => item.id === "nd_after")).not.toHaveProperty("parent");
    for (const item of restored.nodes) {
      expect(item).not.toHaveProperty("width");
      expect(item).not.toHaveProperty("height");
    }
    expect(restored).not.toHaveProperty("notes");
  });
});

const CATALOG: ConnectionCatalogItem[] = [
  { type: "trigger.manual", inputs: [], outputs: [{ port: "main" }] },
  {
    type: "read.sql",
    inputs: [{ port: "main" }],
    outputs: [{ port: "main" }, { port: "error" }],
  },
  {
    type: "write.entity",
    inputs: [{ port: "main" }],
    outputs: [{ port: "main" }, { port: "error" }],
  },
];

describe("graphWithoutUnsetIntegers", () => {
  it("clears a stored run expiry when the draft enters the editor", () => {
    const graph: Graph = {
      nodes: [
        {
          ...node("nd_var", "state.variable", "Step"),
          config: { scope: "run", ttl_sec: 5, operation: "set", name: "step" },
        },
        {
          ...node("nd_site", "state.variable", "Lease"),
          config: { scope: "site", ttl_sec: 5, operation: "set", name: "lease" },
        },
      ],
      edges: [],
      settings: { run_timeout_sec: null, error_channel_id: null },
    };
    const next = graphWithoutUnsetIntegers(graph, [
      {
        type: "state.variable",
        config_schema: {
          type: "object",
          properties: {
            scope: { type: "string", enum: ["site", "channel", "run"] },
            ttl_sec: { type: ["integer", "null"], minimum: 1 },
          },
          allOf: [
            {
              if: { properties: { scope: { const: "run" } }, required: ["scope"] },
              then: { properties: { ttl_sec: { type: "null" } } },
            },
          ],
        },
      },
    ]);
    expect(next.nodes[0]?.config).toEqual({
      scope: "run",
      ttl_sec: null,
      operation: "set",
      name: "step",
    });
    expect(next.nodes[1]?.config).toEqual({
      scope: "site",
      ttl_sec: 5,
      operation: "set",
      name: "lease",
    });
    expect(graph.nodes[0]?.config).toEqual({
      scope: "run",
      ttl_sec: 5,
      operation: "set",
      name: "step",
    });
  });
});

describe("connectionAllowed", () => {
  const chain = {
    nodes: [
      node("nd_trigger", "trigger.manual"),
      node("nd_read", "read.sql"),
      node("nd_write", "write.entity"),
    ],
    edges: [
      edge("ed_1", "nd_trigger", "nd_read"),
      edge("ed_2", "nd_read", "nd_write"),
    ],
  };

  it("allows a trigger main output into a read", () => {
    expect(
      connectionAllowed(
        {
          nodes: [node("nd_trigger", "trigger.manual"), node("nd_read", "read.sql")],
          edges: [],
        },
        CATALOG,
        { source: "nd_trigger", target: "nd_read", sourceHandle: "main", targetHandle: "main" },
      ),
    ).toBe(true);
  });

  it("allows a read to a write when the graph has no trigger yet", () => {
    expect(
      connectionAllowed(
        { nodes: [node("nd_read", "read.sql"), node("nd_write", "write.entity")], edges: [] },
        CATALOG,
        { source: "nd_read", target: "nd_write", sourceHandle: "main", targetHandle: "main" },
      ),
    ).toBe(true);
  });

  it("rejects a self-loop, a duplicate, and a missing port", () => {
    expect(
      connectionAllowed(
        { nodes: [node("nd_read", "read.sql")], edges: [] },
        CATALOG,
        { source: "nd_read", target: "nd_read", sourceHandle: "main", targetHandle: "main" },
      ),
    ).toBe(false);
    expect(
      connectionAllowed(chain, CATALOG, {
        source: "nd_trigger",
        target: "nd_read",
        sourceHandle: "main",
        targetHandle: "main",
      }),
    ).toBe(false);
    expect(
      connectionAllowed(
        {
          nodes: [node("nd_trigger", "trigger.manual"), node("nd_read", "read.sql")],
          edges: [],
        },
        CATALOG,
        { source: "nd_trigger", target: "nd_read", sourceHandle: "error", targetHandle: "main" },
      ),
    ).toBe(false);
  });

  it("allows a cycle and a connection into a trigger input", () => {
    const triggerWithInput: ConnectionCatalogItem[] = [
      { type: "trigger.manual", inputs: [{ port: "main" }], outputs: [{ port: "main" }] },
      ...CATALOG.filter((item) => item.type !== "trigger.manual"),
    ];
    expect(
      connectionAllowed(
        {
          nodes: [node("nd_trigger", "trigger.manual"), node("nd_read", "read.sql")],
          edges: [],
        },
        triggerWithInput,
        { source: "nd_read", target: "nd_trigger", sourceHandle: "main", targetHandle: "main" },
      ),
    ).toBe(true);
    expect(
      connectionAllowed(chain, CATALOG, {
        source: "nd_write",
        target: "nd_read",
        sourceHandle: "main",
        targetHandle: "main",
      }),
    ).toBe(true);
  });

  it("allows a cycle through a loop-back port and several edges into one input", () => {
    const catalog: ConnectionCatalogItem[] = [
      ...CATALOG,
      {
        type: "volume.for",
        inputs: [{ port: "main" }, { port: "loop" }],
        outputs: [{ port: "each" }, { port: "done" }],
      },
      {
        type: "transform.merge",
        inputs: [{ port: "main" }],
        outputs: [{ port: "main" }],
      },
      {
        type: "transform.if",
        inputs: [{ port: "main" }],
        outputs: [{ port: "true" }, { port: "false" }],
      },
    ];
    const nodes = [
      node("nd_for", "volume.for"),
      node("nd_body", "read.sql"),
      node("nd_left", "read.sql"),
      node("nd_right", "read.sql"),
      node("nd_merge", "transform.merge"),
    ];
    expect(
      connectionAllowed(
        {
          nodes,
          edges: [edge("ed_each", "nd_for", "nd_body", "each", "main")],
        },
        catalog,
        {
          source: "nd_body",
          target: "nd_for",
          sourceHandle: "main",
          targetHandle: "loop",
        },
      ),
    ).toBe(true);
    const merged = {
      nodes,
      edges: [edge("ed_left", "nd_left", "nd_merge")],
    };
    expect(
      connectionAllowed(merged, catalog, {
        source: "nd_right",
        target: "nd_merge",
        sourceHandle: "main",
        targetHandle: "main",
      }),
    ).toBe(true);
    expect(
      outputTargetTypes({ nodes: [node("nd_if", "transform.if")], edges: [] }, catalog, "nd_if", "true").map(
        (item) => item.type,
      ),
    ).toContain("read.sql");
  });

  it("checks real ports even when a node has the former probe id", () => {
    const graph = {
      nodes: [node("__probe_node__", "trigger.manual"), node("target", "write.entity")],
      edges: [edge("wire", "__probe_node__", "target")],
    };
    expect(outputTargetTypes(graph, CATALOG, "__probe_node__", "main").map((s) => s.type))
      .toContain("read.sql");
    expect(insertableTypes(graph, CATALOG, graph.edges[0]).map((s) => s.type))
      .toContain("read.sql");
  });

  it("filters incompatible catalog ports and accepts unknown outputs", () => {
    const catalog = [
      { type: "source", inputs: [], outputs: [{ port: "main", coarse_type: "object" }] },
      { type: "step", inputs: [{ port: "main", coarse_type: "items" }], outputs: [] },
    ];
    const graph = { nodes: [node("a", "source"), node("b", "step")], edges: [] };
    expect(outputTargetTypes(graph, catalog, "a", "main")).toEqual([]);
    expect(connectionAllowed(graph, catalog, { source: "a", target: "b" })).toBe(false);
    catalog[0].outputs[0].coarse_type = "unknown";
    expect(outputTargetTypes(graph, catalog, "a", "main")).toEqual([catalog[1]]);
    expect(connectionAllowed(graph, catalog, { source: "a", target: "b" })).toBe(true);
  });

  it("lists node types that can accept an output", () => {
    const types = outputTargetTypes(
      { nodes: [node("nd_trigger", "trigger.manual")], edges: [] },
      CATALOG,
      "nd_trigger",
      "main",
    ).map((item) => item.type);
    expect(types).toEqual(["read.sql", "write.entity"]);
  });
});

describe("insertableTypes", () => {
  type Item = ConnectionCatalogItem & { trigger?: boolean };
  const catalog: Item[] = [
    { type: "trigger.manual", trigger: true, inputs: [{ port: "main" }], outputs: [{ port: "main" }] },
    { type: "read.sql", inputs: [{ port: "main" }], outputs: [{ port: "main" }] },
    {
      type: "transform.if",
      inputs: [{ port: "main" }],
      outputs: [{ port: "true" }, { port: "false" }],
    },
    {
      type: "volume.for",
      inputs: [{ port: "main" }, { port: "loop" }],
      outputs: [{ port: "each" }, { port: "done" }],
    },
    { type: "transform.merge", inputs: [{ port: "main" }], outputs: [{ port: "main" }] },
    { type: "write.sink", inputs: [{ port: "main" }], outputs: [] },
  ];
  const nodes = [
    node("nd_trigger", "trigger.manual"),
    node("nd_if", "transform.if"),
    node("nd_for", "volume.for"),
    node("nd_read", "read.sql"),
    node("nd_left", "read.sql"),
    node("nd_right", "read.sql"),
    node("nd_merge", "transform.merge"),
  ];
  const expectTypes = (
    source: string,
    sourcePort: string,
    target: string,
    targetPort: string,
  ) =>
    insertableTypes(
      { nodes, edges: [edge("ed_mid", source, target, sourcePort, targetPort)] },
      catalog,
      {
        source: { node_id: source, port: sourcePort },
        target: { node_id: target, port: targetPort },
      },
    ).map((item) => item.type);

  it("lists types that can sit on an If true or false edge, and never a trigger", () => {
    const expected = ["read.sql", "transform.if", "volume.for", "transform.merge"];
    expect(expectTypes("nd_if", "true", "nd_read", "main")).toEqual(expected);
    expect(expectTypes("nd_if", "false", "nd_read", "main")).toEqual(expected);
  });

  it("lists types that can sit on For each, done, and loop edges", () => {
    const expected = ["read.sql", "transform.if", "volume.for", "transform.merge"];
    expect(expectTypes("nd_for", "each", "nd_read", "main")).toEqual(expected);
    expect(expectTypes("nd_for", "done", "nd_read", "main")).toEqual(expected);
    expect(expectTypes("nd_read", "main", "nd_for", "loop")).toEqual(expected);
  });

  it("still lists types into Merge when that input already has an edge", () => {
    const types = insertableTypes(
      {
        nodes,
        edges: [
          edge("ed_left", "nd_left", "nd_merge"),
          edge("ed_right", "nd_right", "nd_merge"),
        ],
      },
      catalog,
      {
        source: { node_id: "nd_left", port: "main" },
        target: { node_id: "nd_merge", port: "main" },
      },
    ).map((item) => item.type);
    expect(types).toEqual(["read.sql", "transform.if", "volume.for", "transform.merge"]);
    expect(types).not.toContain("trigger.manual");
    expect(types).not.toContain("write.sink");
  });
});

describe("validation schedule keys", () => {
  const settings = { run_timeout_sec: null, error_channel_id: null };

  it("ignores notes but includes priority when comparing content", () => {
    const graph: Graph = {
      nodes: [node("nd_read", "read.sql", "Read")],
      edges: [],
      settings,
    };
    const moved: Graph = {
      ...graph,
      nodes: [{ ...graph.nodes[0]!, execution_order: 3 }],
    };
    expect(validationContentKey(graph)).not.toBe(validationContentKey(moved));
    const noted: Graph = {
      ...graph,
      notes: [
        {
          id: "nt_1",
          position: { x: 1, y: 1 },
          size: { width: 240, height: 120 },
          text: "aside",
        },
      ],
    };
    const rewritten: Graph = {
      ...noted,
      notes: [{ ...noted.notes![0]!, text: "moved aside", position: { x: 9, y: 9 } }],
    };
    expect(validationContentKey(noted)).toBe(validationContentKey(graph));
    expect(validationContentKey(rewritten)).toBe(validationContentKey(graph));
  });

  it("does not treat a note id as a connection endpoint", () => {
    const withNote = {
      nodes: [node("nd_read", "read.sql"), node("nd_write", "write.entity")],
      edges: [] as Graph["edges"],
      notes: [
        {
          id: "nt_1",
          position: { x: 0, y: 0 },
          size: { width: 240, height: 120 },
          text: "",
        },
      ],
    };
    expect(
      connectionAllowed(withNote, CATALOG, {
        source: "nd_read",
        target: "nd_write",
        sourceHandle: "main",
        targetHandle: "main",
      }),
    ).toBe(true);
    expect(
      connectionAllowed(withNote, CATALOG, {
        source: "nt_1",
        target: "nd_write",
        sourceHandle: "main",
        targetHandle: "main",
      }),
    ).toBe(false);
  });

  it("validates a loaded draft immediately and later content after a pause", () => {
    const graph: Graph = {
      nodes: [node("nd_read", "read.sql", "Read")],
      edges: [],
      settings,
    };
    const renamed: Graph = {
      ...graph,
      nodes: [{ ...graph.nodes[0]!, name: "Suppliers" }],
    };
    const added: Graph = {
      ...graph,
      nodes: [...graph.nodes, node("nd_write", "write.entity", "Write")],
    };
    const first = validationContentKey(graph);
    expect(validationContentKey(renamed)).not.toBe(first);
    expect(validationContentKey(added)).not.toBe(first);

    expect(validationDelay(true)).toBe(0);
    expect(validationDelay(false)).toBe(VALIDATION_PAUSE_MS);
  });

  it("drops a validation result after the graph content has moved on", () => {
    const settings = { run_timeout_sec: null, error_channel_id: null };
    const broken: Graph = {
      nodes: [node("nd_read", "read.sql", "")],
      edges: [],
      settings,
    };
    const fixed: Graph = {
      ...broken,
      nodes: [{ ...broken.nodes[0]!, name: "Suppliers" }],
    };
    const moved: Graph = {
      ...fixed,
      nodes: [{ ...fixed.nodes[0]!, execution_order: 3 }],
    };

    expect(validationResultApplies(broken, fixed)).toBe(false);
    expect(validationResultApplies(fixed, null)).toBe(false);
    expect(validationResultApplies(fixed, moved)).toBe(false);
    expect(validationResultApplies(moved, fixed)).toBe(false);
  });
});

it("ignores object key order but preserves array order for draft comparisons", () => {
  const graph: Graph = {
    nodes: [node("a", "read.sql"), node("b", "read.sql")],
    edges: [],
    settings: { run_timeout_sec: null, error_channel_id: null },
  };
  expect(graphKey(graph)).toEqual(graphKey({
    settings: { error_channel_id: null, run_timeout_sec: null },
    edges: [],
    nodes: graph.nodes,
  }));
  expect(graphKey(graph)).not.toEqual(graphKey({ ...graph, nodes: [...graph.nodes].reverse() }));
});
