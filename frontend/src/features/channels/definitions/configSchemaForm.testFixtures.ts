import type { SchemaObject } from "./configSchemaForm";

const json = { type: ["object", "array", "string", "number", "boolean", "null"] };
const writes = ["set", "set_if_absent", "compare_and_set"];

export const variableSchema: SchemaObject = {
  type: "object",
  required: ["operation", "name"],
  properties: {
    scope: { type: "string", enum: ["site", "channel", "run"], default: "site" },
    operation: { type: "string", enum: ["get", "delete", ...writes] },
    name: { type: "string", "x-refraq-template": { type: "string" } },
    value: { type: "string", "x-refraq-template": json },
    expected: { type: "string", "x-refraq-template": json },
    ttl_sec: { type: ["integer", "null"], minimum: 1 },
  },
  allOf: [
    {
      if: {
        properties: { operation: { enum: writes } },
        required: ["operation"],
      },
      then: { required: ["value"] },
    },
    {
      if: { properties: { operation: { const: "compare_and_set" } }, required: ["operation"] },
      then: { required: ["expected"] },
    },
    {
      if: { properties: { scope: { const: "run" } }, required: ["scope"] },
      then: { properties: { ttl_sec: { type: "null" } } },
    },
  ],
};
