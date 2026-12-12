import { describe, expect, it } from "vitest";

import type { SchemaObject } from "@/features/channels/definitions/configSchemaForm";
import zh from "@/locales/zh-CN/common.json";
import {
  completionSamples,
  fieldWasEdited,
  recordedField,
  resolvedText,
  templateBaseline,
  templateCompletions,
  templateInsertion,
  templatePreview,
  templateRule,
  typeBadge,
  typeMark,
  upstreamOutputs,
} from "@/features/channels/definitions/templateLogic";
import type { SelfScope } from "@/features/channels/definitions/templateScope";

const LIST = { type: "array", items: { type: "object" } } as const;

describe("typeBadge", () => {
  it("names a dataset reference instead of an anonymous object", () => {
    expect(
      typeBadge({ type: "object", "x-refraq-dataset-reference": true }),
    ).toBe("dataset");
    expect(
      typeBadge({ type: ["array", "object"], "x-refraq-dataset-reference": true }),
    ).toBe("list | dataset");
    expect(typeBadge({ type: "object" })).toBe("object");
  });
});

describe("typeMark", () => {
  const catalog = zh as Record<string, string>;
  const t = (key: string) => catalog[key] ?? key;

  it("localizes each token and keeps dataset sentences whole", () => {
    for (const token of [
      "string",
      "number",
      "integer",
      "boolean",
      "object",
      "array",
      "list",
      "unknown",
      "attribute",
    ]) {
      const sentence = catalog[`channels.template.type.${token}`];
      expect(sentence).toBeTruthy();
      expect(sentence).not.toBe(token);
      expect(typeMark(t, token)).toBe(sentence);
    }
    expect(typeMark(t, "string | number")).toBe(
      `${catalog["channels.template.type.string"]} | ${catalog["channels.template.type.number"]}`,
    );
    expect(typeMark(t, "dataset")).toBe(catalog["channels.config.datasetReference"]);
    expect(typeMark(t, "list | dataset")).toBe(catalog["channels.config.datasetOrList"]);
    expect(typeMark((key) => key, "string")).toBe("string");
  });
});

describe("templatePreview", () => {
  it("accepts static JSON for a list without braces", () => {
    expect(templatePreview('[{"sku": "BT-abc"}]', LIST).state).toBe("ok");
  });

  it("rejects static text that is not the declared type", () => {
    expect(templatePreview("not-json", LIST).state).toBe("error");
  });

  it("defers a whole expression and keeps a string concatenation typed", () => {
    expect(templatePreview('{{ "def" }}', { type: "string" }).state).toBe("deferred");
    expect(templatePreview('abc{{ "def" }}', { type: "string" }).state).toBe("string");
    expect(templatePreview('[{"sku": "{{ 1 }}"}]', LIST).state).toBe("deferred");
  });

  it("treats an escaped brace as static text", () => {
    expect(templatePreview("\\{{ not code }}", { type: "string" })).toEqual({
      state: "ok",
      value: "{{ not code }}",
    });
  });

  it("marks an unclosed expression before a schema is known", () => {
    expect(templatePreview("{{ self.read", { type: "string" }).state).toBe("invalid");
    expect(templatePreview("{{  }}", null).state).toBe("invalid");
    expect(templatePreview("hello", null).state).toBe("unknown");
  });

  it("keeps quoted text as the string value", () => {
    const preview = templatePreview('"BT-abc"', { type: "string" });
    expect(preview).toEqual({ state: "ok", value: '"BT-abc"' });
    expect(resolvedText('"BT-abc"')).toBe('"\\"BT-abc\\""');
  });

  it("rejects a quoted integer and accepts a bare integer", () => {
    expect(templatePreview('"8"', { type: "integer" }).state).toBe("error");
    expect(templatePreview("8", { type: "integer" })).toEqual({ state: "ok", value: 8 });
  });

  it("names the reading rule from the declared type", () => {
    expect(templateRule({ type: ["string", "null"] })).toBe("text");
    expect(templateRule({ type: "integer" })).toBe("json");
    expect(templateRule(null)).toBeNull();
  });

  it("shortens a long resolved value", () => {
    const shown = resolvedText("x".repeat(90));
    expect(shown).toHaveLength(80);
    expect(shown.endsWith("…")).toBe(true);
  });
});

const NO_CONTEXT = { channel: null, run: null, platform: null } as const;

function scopeOf(
  nodes: SelfScope["nodes"],
  context: SelfScope["context"] = NO_CONTEXT,
): SelfScope {
  return { nodes, context };
}

const READ_SCHEMA: SchemaObject = {
  type: "object",
  additionalProperties: false,
  properties: { rows: { type: "array" }, count: { type: "integer" } },
};

const MANUAL_SCHEMA: SchemaObject = {
  type: "object",
  additionalProperties: false,
  properties: {
    test: { type: "string" },
    triggered_at: { type: "string" },
    triggered_by: {
      type: "object",
      additionalProperties: false,
      properties: { id: { type: "string" }, name: { type: "string" } },
    },
  },
};

describe("completion", () => {
  const upstream = scopeOf([
    {
      ref: "read_entity",
      name: "Read entity",
      schema: READ_SCHEMA,
      sample: { rows: [], count: 0, extra: true },
    },
  ]);
  const roots = [
    "self.read_entity",
    "self.nodes",
    "self.channel",
    "self.run",
    "self.platform",
  ];

  it("suggests upstream refs and context names inside an expression", () => {
    const inside = templateCompletions("{{ self.", 8, false, upstream);
    expect(inside?.options).toEqual(roots);
    expect(templateCompletions("self.", 5, false, upstream)).toBeNull();
    expect(templateCompletions("{{ ", 3, true, upstream)?.options).toEqual(roots);
    expect(templateCompletions("{{ ", 3, false, upstream)).toBeNull();
    expect(templateCompletions('{{ "self.', 9, true, upstream)).toBeNull();
  });

  it("suggests upstream display names inside a node key", () => {
    const text = '{{ self.nodes["';
    expect(templateCompletions(text, text.length, false, upstream)).toEqual({
      from: 3,
      options: ['self.nodes["Read entity"]'],
    });
    const partial = '{{ self.nodes["Hold';
    expect(
      templateCompletions(
        partial,
        partial.length,
        true,
        scopeOf([
          ...upstream.nodes,
          { ref: "hold", name: "Hold", schema: null, sample: undefined },
        ]),
      )?.options,
    ).toEqual(['self.nodes["Hold"]']);
  });

  it("suggests the root on an explicit invoke inside empty braces", () => {
    const text = "{{  }}";
    const found = templateCompletions(text, 3, true, upstream);
    expect(found?.options).toEqual(roots);
    expect(templateCompletions(text, 3, false, upstream)).toBeNull();
  });

  it("suggests the next member of a closed schema and ignores sample keys", () => {
    const text = "{{ self.read_entity.output.";
    expect(templateCompletions(text, text.length, false, upstream)?.options).toEqual([
      "self.read_entity.output.rows",
      "self.read_entity.output.count",
    ]);
  });

  it("suggests output after a node ref and walks nested properties", () => {
    const manual = scopeOf([
      {
        ref: "run_manually",
        name: "Run",
        schema: MANUAL_SCHEMA,
        sample: { test: "2026-10-14T", surprise: 1, triggered_by: { id: "u", name: "root" } },
      },
    ]);
    const refDot = "{{ self.run_manually.";
    expect(templateCompletions(refDot, refDot.length, false, manual)?.options).toEqual([
      "self.run_manually.output",
    ]);
    const nested = "{{ self.run_manually.output.triggered_by.";
    expect(templateCompletions(nested, nested.length, false, manual)?.options).toEqual([
      "self.run_manually.output.triggered_by.id",
      "self.run_manually.output.triggered_by.name",
    ]);
    const named = '{{ self.nodes["Run"].output.';
    expect(templateCompletions(named, named.length, false, manual)?.options).toEqual([
      'self.nodes["Run"].output.test',
      'self.nodes["Run"].output.triggered_at',
      'self.nodes["Run"].output.triggered_by',
    ]);
  });

  it("merges sample keys when the schema does not close additional properties", () => {
    const open = scopeOf([
      {
        ref: "read_entity",
        name: "Read entity",
        schema: { type: "object", properties: { rows: { type: "array" } } },
        sample: { rows: [], extra: 1 },
      },
    ]);
    const text = "{{ self.read_entity.output.";
    expect(templateCompletions(text, text.length, false, open)?.options).toEqual([
      "self.read_entity.output.rows",
      "self.read_entity.output.extra",
    ]);
    const sampled = scopeOf([
      { ref: "read_entity", name: "Read entity", schema: null, sample: { rows: [] } },
    ]);
    expect(templateCompletions(text, text.length, false, sampled)?.options).toEqual([
      "self.read_entity.output.rows",
    ]);
  });

  it("suggests parameter keys from the platform schema", () => {
    const platform: SchemaObject = {
      type: "object",
      additionalProperties: false,
      properties: {
        parameters: {
          type: "object",
          additionalProperties: false,
          properties: {
            schedule_timezone: { type: "string" },
            keep_days: { type: "integer" },
          },
        },
      },
    };
    const text = "{{ self.platform.parameters.";
    expect(
      templateCompletions(text, text.length, false, scopeOf([], { ...NO_CONTEXT, platform }))
        ?.options,
    ).toEqual([
      "self.platform.parameters.schedule_timezone",
      "self.platform.parameters.keep_days",
    ]);
  });
});

const STEP = {
  type: "object",
  additionalProperties: false,
  properties: { current: {}, index: {}, count: {} },
} as const;
const DONE = {
  type: "object",
  additionalProperties: false,
  properties: { current: {}, index: {}, count: {}, iterations: {} },
} as const;

describe("upstreamOutputs", () => {
  it("lists ancestors and not the node itself", () => {
    const found = upstreamOutputs(
      "write",
      [
        { id: "trigger", ref: "run_manually", name: "Run" },
        { id: "read", ref: "read_entity", name: "Read" },
        { id: "write", ref: "write_entity", name: "Write" },
      ],
      [
        { source: "trigger", target: "read" },
        { source: "read", target: "write" },
      ],
      new Map([["read", { type: "object", properties: { rows: {} } }]]),
      new Map([["trigger", { test: "x" }]]),
    );
    expect(found.map((item) => item.ref).sort()).toEqual(["read_entity", "run_manually"]);
    expect(found.find((item) => item.ref === "read_entity")?.schema?.properties).toHaveProperty(
      "rows",
    );
    expect(found.find((item) => item.ref === "run_manually")?.sample).toEqual({ test: "x" });
  });

  it("reads the For upstream inside the body and iterations after done", () => {
    const nodes = [
      { id: "trigger", ref: "run_manually", name: "Run" },
      { id: "loop", ref: "walk", name: "Walk" },
      { id: "body", ref: "step", name: "Step", parent: "loop" },
      { id: "later", ref: "later", name: "Later", parent: "loop" },
      { id: "after", ref: "after", name: "After" },
    ];
    const edges = [
      { source: "trigger", target: "loop", sourcePort: "main", targetPort: "main" },
      { source: "loop", target: "body", sourcePort: "each", targetPort: "main" },
      { source: "body", target: "later", sourcePort: "main", targetPort: "main" },
      { source: "body", target: "loop", sourcePort: "main", targetPort: "main" },
      { source: "later", target: "after", sourcePort: "main", targetPort: "main" },
      { source: "loop", target: "after", sourcePort: "done", targetPort: "main" },
    ];
    const schemas = new Map<string, { type: string; properties: Record<string, unknown> } | null>([
      ["loop:each", STEP],
      ["loop:done", DONE],
    ]);
    const inside = upstreamOutputs("body", nodes, edges, schemas);
    expect(inside.map((item) => item.ref).sort()).toEqual(["run_manually", "walk"]);
    expect(inside.map((item) => item.ref)).not.toContain("later");
    expect(inside.find((item) => item.ref === "walk")?.schema).toEqual(STEP);
    const text = "{{ self.walk.output.";
    expect(templateCompletions(text, text.length, false, scopeOf(inside))?.options).toEqual([
      "self.walk.output.current",
      "self.walk.output.index",
      "self.walk.output.count",
    ]);

    const after = upstreamOutputs("after", nodes, edges, schemas);
    expect(after.map((item) => item.ref)).not.toContain("step");
    expect(after.map((item) => item.ref)).not.toContain("later");
    expect(after.find((item) => item.ref === "walk")?.schema).toEqual(DONE);
    const doneText = "{{ self.walk.output.";
    const doneOptions = templateCompletions(doneText, doneText.length, false, scopeOf(after))?.options;
    expect(doneOptions).toContain("self.walk.output.iterations");
    expect(doneOptions).not.toContain("self.walk.output.results");
  });

  it("offers last after an Until done and drills sample keys under it", () => {
    const untilDone = {
      type: "object",
      additionalProperties: false,
      properties: {
        index: { type: "integer" },
        count: { type: "integer" },
        last: { type: ["object", "null"] },
      },
    };
    const nodes = [
      { id: "trigger", ref: "run_manually", name: "Run" },
      { id: "loop", ref: "walk", name: "Walk" },
      { id: "body", ref: "step", name: "Step", parent: "loop" },
      { id: "after", ref: "after", name: "After" },
    ];
    const edges = [
      { source: "trigger", target: "loop", sourcePort: "main", targetPort: "main" },
      { source: "loop", target: "body", sourcePort: "each", targetPort: "main" },
      { source: "loop", target: "after", sourcePort: "done", targetPort: "main" },
    ];
    const schemas = new Map<string, SchemaObject | null>([["loop:done", untilDone]]);
    const doneText = "{{ self.walk.output.";
    const lastText = "{{ self.walk.output.last.";
    const nested = "{{ self.walk.output.last.extract.";
    const withSample = upstreamOutputs(
      "after",
      nodes,
      edges,
      schemas,
      new Map([["loop", { index: 1, count: 2, last: { extract: { count: 1 } } }]]),
    );
    expect(templateCompletions(doneText, doneText.length, false, scopeOf(withSample))?.options).toEqual([
      "self.walk.output.index",
      "self.walk.output.count",
      "self.walk.output.last",
    ]);
    expect(templateCompletions(lastText, lastText.length, false, scopeOf(withSample))?.options).toEqual([
      "self.walk.output.last.extract",
    ]);
    expect(templateCompletions(nested, nested.length, false, scopeOf(withSample))?.options).toEqual([
      "self.walk.output.last.extract.count",
    ]);

    const withoutSample = upstreamOutputs("after", nodes, edges, schemas);
    expect(templateCompletions(doneText, doneText.length, false, scopeOf(withoutSample))?.options).toEqual([
      "self.walk.output.index",
      "self.walk.output.count",
      "self.walk.output.last",
    ]);
    expect(templateCompletions(lastText, lastText.length, false, scopeOf(withoutSample))).toBeNull();

    const emptyLast = upstreamOutputs(
      "after",
      nodes,
      edges,
      schemas,
      new Map([["loop", { index: 0, count: 1, last: {} }]]),
    );
    expect(templateCompletions(doneText, doneText.length, false, scopeOf(emptyLast))?.options).toContain(
      "self.walk.output.last",
    );
    expect(templateCompletions(doneText, doneText.length, false, scopeOf(emptyLast))?.options).not.toContain(
      "self.walk.output.iterations",
    );
    expect(templateCompletions(lastText, lastText.length, false, scopeOf(emptyLast))).toBeNull();
  });

  it("offers direct children when the declaration has round templates, and not for an empty or null declaration", () => {
    const declarations = new Map<string, { round_templates: string[] } | null>([
      ["lab.hold", { round_templates: ["until"] }],
      ["volume.for", { round_templates: [] }],
      ["volume.until", null],
      ["trigger.manual", null],
      ["transform.set_fields", null],
    ]);
    const stamp = <T extends { nodeType: string }>(node: T) => ({
      ...node,
      container: declarations.get(node.nodeType) ?? null,
    });
    const nodes = [
      stamp({ id: "trigger", ref: "run_manually", name: "Run", nodeType: "trigger.manual" }),
      stamp({ id: "loop", ref: "hold", name: "Hold", nodeType: "lab.hold" }),
      stamp({ id: "body", ref: "step", name: "Step", parent: "loop", nodeType: "transform.set_fields" }),
      stamp({ id: "later", ref: "later", name: "Later", parent: "loop", nodeType: "transform.set_fields" }),
      stamp({ id: "leaf", ref: "leaf", name: "Leaf", parent: "body", nodeType: "transform.set_fields" }),
      stamp({ id: "after", ref: "after", name: "After", nodeType: "transform.set_fields" }),
    ];
    const edges = [
      { source: "trigger", target: "loop", sourcePort: "main" },
      { source: "loop", target: "body", sourcePort: "each" },
      { source: "body", target: "later", sourcePort: "main" },
      { source: "loop", target: "after", sourcePort: "done" },
    ];
    const schemas = new Map<string, { type: string; properties: Record<string, unknown> } | null>([
      ["body", { type: "object", properties: { n: {} } }],
    ]);
    const found = upstreamOutputs("loop", nodes, edges, schemas);
    expect(found.map((item) => item.ref).sort()).toEqual(["later", "run_manually", "step"]);
    expect(found.find((item) => item.ref === "step")?.schema?.properties).toHaveProperty("n");
    const text = "{{ self.";
    const options = templateCompletions(text, text.length, false, scopeOf(found))?.options ?? [];
    expect(options).toContain("self.step");
    expect(options).toContain("self.later");
    expect(options).not.toContain("self.leaf");
    expect(options).not.toContain("self.after");
    expect(options).not.toContain("self.hold");

    const forNodes = nodes.map((node) =>
      node.id === "loop" ? stamp({ ...node, nodeType: "volume.for" }) : node,
    );
    const insideFor = upstreamOutputs("loop", forNodes, edges, schemas);
    expect(insideFor.map((item) => item.ref)).toEqual(["run_manually"]);

    const untilNodes = nodes.map((node) =>
      node.id === "loop" ? stamp({ ...node, nodeType: "volume.until" }) : node,
    );
    const insideUntil = upstreamOutputs("loop", untilNodes, edges, schemas);
    expect(insideUntil.map((item) => item.ref)).toEqual(["run_manually"]);
  });
});

describe("templateInsertion", () => {
  const path = "self.walk.output.current.code";

  it("wraps a path outside an expression and inserts the bare path inside", () => {
    expect(templateInsertion("select ", 7, path)).toBe(`{{ ${path} }}`);
    const open = "{{ self.walk.output.";
    expect(templateInsertion(open, open.length, path)).toBe(path);
    const between = "id = {{ self.read.output. }} and 1";
    const cursor = between.indexOf("}}");
    expect(templateInsertion(between, cursor, path)).toBe(path);
  });
});

describe("recorded field", () => {
  it("reads a value or an error at a configuration path", () => {
    expect(recordedField(null, ["sql"])).toEqual({ state: "absent" });
    expect(recordedField({ sql: { value: "select 1" } }, ["sql"])).toEqual({
      state: "value",
      value: "select 1",
    });
    expect(
      recordedField(
        { "fields.0.value": { error: { code: "CHANNEL_NODE_FAILED", message: "bad" } } },
        ["fields", 0, "value"],
      ),
    ).toEqual({ state: "error", code: "CHANNEL_NODE_FAILED", message: "bad" });
    expect(recordedField({ sql: { value: null } }, ["name"])).toEqual({ state: "absent" });
    expect(recordedField({ sql: { value: null } }, ["sql"])).toEqual({ state: "value", value: null });
  });

  it("compares a field with the run snapshot and ignores a missing run", () => {
    expect(templateBaseline({ sql: "select 1" }, ["sql"])).toBe("select 1");
    expect(templateBaseline({ fields: [{ value: "{{ 1 }}" }] }, ["fields", 0, "value"])).toBe(
      "{{ 1 }}",
    );
    expect(templateBaseline({ sql: "select 1" }, ["missing"])).toBe("");
    expect(templateBaseline({ fields: [] }, ["fields", 0, "value"])).toBe("");
    expect(fieldWasEdited("select 1", "select 1")).toBe(false);
    expect(fieldWasEdited("select 2", "select 1")).toBe(true);
    expect(fieldWasEdited("select 1", null)).toBe(false);
  });
});

describe("array element completion", () => {
  const rowsSchema: SchemaObject = {
    type: "object",
    properties: {
      rows: {
        type: "array",
        items: {
          type: "object",
          properties: { code: { type: "string" }, name: { type: "string" } },
        },
      },
    },
  };

  it("offers element properties and observed keys after an index", () => {
    const open = scopeOf([
      {
        ref: "read",
        name: "Read",
        schema: rowsSchema,
        sample: { rows: [{ code: "S", extra: 1, "not ident": true }] },
      },
    ]);
    const text = "{{ self.read.output.rows[0].";
    expect(templateCompletions(text, text.length, false, open)?.options).toEqual([
      "self.read.output.rows[0].code",
      "self.read.output.rows[0].name",
      "self.read.output.rows[0].extra",
    ]);
    const dotted = "{{ self.read.output.rows.";
    expect(templateCompletions(dotted, dotted.length, false, open)).toBeNull();
  });

  it("stays on a closed element schema and still offers schema keys for a missing element", () => {
    const closed = scopeOf([
      {
        ref: "read",
        name: "Read",
        schema: {
          type: "object",
          properties: {
            rows: {
              type: "array",
              items: {
                type: "object",
                additionalProperties: false,
                properties: { code: { type: "string" }, name: { type: "string" } },
              },
            },
          },
        },
        sample: { rows: [{ code: "S", extra: 1 }] },
      },
    ]);
    const text = "{{ self.read.output.rows[0].";
    expect(templateCompletions(text, text.length, false, closed)?.options).toEqual([
      "self.read.output.rows[0].code",
      "self.read.output.rows[0].name",
    ]);
    const empty = scopeOf([
      {
        ref: "read",
        name: "Read",
        schema: rowsSchema,
        sample: { rows: [] },
      },
    ]);
    expect(templateCompletions(text, text.length, false, empty)?.options).toEqual([
      "self.read.output.rows[0].code",
      "self.read.output.rows[0].name",
    ]);
    const observed = scopeOf([
      { ref: "read", name: "Read", schema: null, sample: { rows: [{ qty: 2 }] } },
    ]);
    expect(templateCompletions(text, text.length, false, observed)?.options).toEqual([
      "self.read.output.rows[0].qty",
    ]);
  });
});

describe("completionSamples", () => {
  it("keeps upstream values from this scope and skips a node that was not recorded", () => {
    const samples = completionSamples([
      { node_id: "read", state: "ok", value: { rows: [{ code: "S" }] } },
      { node_id: "miss", state: "not_recorded", value: null },
      { node_id: "bad", state: "failed", value: { rows: [] } },
    ]);
    expect(samples.get("read")).toEqual({ rows: [{ code: "S" }] });
    expect(samples.has("miss")).toBe(false);
    expect(samples.get("bad")).toEqual({ rows: [] });
  });
});
