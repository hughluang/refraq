import {
  SUBCHANNEL_PARAM_NAME_RE,
  subchannelParamSchema,
} from "@/features/channels/definitions/CallChannelFields";
import {
  fieldsFromSchema,
  normalizeConfig,
  type SchemaObject,
} from "@/features/channels/definitions/configSchemaForm";
import {
  SUBCHANNEL_PARAM_TYPES,
  type SubchannelParamType,
} from "@/features/channels/definitions/SubchannelTriggerFields";
import type {
  ContainerDeclaration,
  Graph,
  GraphNode,
  GraphEdge,
  GraphNote,
  GraphProblem,
  GraphSettings,
  NodeTypeSpec,
} from "@/features/channels/definitions/types";
import { ApiError } from "@/lib/api";

export type FlowNodeData = {
  nodeType: string;
  ref: string;
  name: string;
  config: Record<string, unknown>;
  onError: GraphNode["on_error"];
  retry: GraphNode["retry"];
  trigger: boolean;
  /** `null` is not a Container. Empty `round_templates` is still a Container. */
  container: ContainerDeclaration | null;
  problem: boolean;
  typeVersion: number;
  executionOrder: number;
};

export type FlowNodeShape = {
  id: string;
  position: { x: number; y: number };
  data: FlowNodeData;
  /** Set only when the graph node has `parent`. React Flow's field; the graph field is `parent`. */
  parentId?: string;
};

export type FlowEdgeShape = {
  id: string;
  source: string;
  target: string;
  sourceHandle?: string | null;
  targetHandle?: string | null;
  problem?: boolean;
};

/** React Flow shape for a note. `data` is not `FlowNodeData`. */
export type FlowNoteShape = {
  id: string;
  position: { x: number; y: number };
  width: number;
  height: number;
  data: { text: string };
};

export function newGraphId(prefix: "nd" | "ed" | "nt"): string {
  const bytes = crypto.randomUUID().replace(/-/g, "").slice(0, 12);
  return `${prefix}_${bytes}`;
}

export function nodeRef(type: string, used: Iterable<string>): string {
  const base = type.replace(/\./g, "_").replace(/[^A-Za-z0-9_]/g, "") || "node";
  const taken = new Set(used);
  const reserved = new Set(["nodes", "channel", "run", "platform"]);
  let ref = base;
  let n = 2;
  while (taken.has(ref) || reserved.has(ref)) {
    ref = `${base}_${n}`;
    n += 1;
  }
  return ref;
}

function copyContainer(
  container: ContainerDeclaration | null | undefined,
): ContainerDeclaration | null {
  if (container == null) return null;
  return { round_templates: [...container.round_templates] };
}

export function flowFromGraph(
  graph: Graph,
  triggerTypes: ReadonlySet<string>,
  containers: ReadonlyMap<string, ContainerDeclaration | null> = new Map(),
): { nodes: FlowNodeShape[]; edges: FlowEdgeShape[]; notes: FlowNoteShape[] } {
  return {
    notes: (graph.notes ?? []).map((note) => ({
      id: note.id,
      position: { x: note.position.x, y: note.position.y },
      width: note.size.width,
      height: note.size.height,
      data: { text: note.text },
    })),
    nodes: graph.nodes.map((node) => {
      const flowNode: FlowNodeShape = {
        id: node.id,
        position: { x: 0, y: 0 },
        data: {
          nodeType: node.type,
          ref: node.ref || nodeRef(node.type, graph.nodes.map((item) => item.ref).filter(Boolean)),
          name: node.name,
          config: node.config,
          onError: node.on_error,
          retry: node.retry,
          trigger: triggerTypes.has(node.type),
          container: copyContainer(containers.get(node.type)),
          problem: false,
          typeVersion: node.type_version ?? 1,
          executionOrder: node.execution_order,
        },
      };
      if (node.parent) flowNode.parentId = node.parent;
      return flowNode;
    }),
    edges: graph.edges.map((edge) => ({
      id: edge.id,
      source: edge.source.node_id,
      target: edge.target.node_id,
      sourceHandle: edge.source.port,
      targetHandle: edge.target.port,
    })),
  };
}

export function normalizeDraftGraph(
  graph: Graph,
  types: readonly Pick<NodeTypeSpec, "type" | "config_schema">[],
): Graph {
  const schemas = new Map(types.map((item) => [item.type, item.config_schema]));
  return {
    ...graph,
    nodes: graph.nodes.map((node) => {
      const schema = schemas.get(node.type);
      if (!schema) return node;
      return { ...node, config: normalizeConfig(node.config, fieldsFromSchema(schema)) };
    }),
  };
}

export function graphFromFlow(
  nodes: FlowNodeShape[],
  edges: FlowEdgeShape[],
  settings: GraphSettings,
  notes: FlowNoteShape[] = [],
): Graph {
  const graph: Graph = {
    nodes: nodes.map((node) => {
      const graphNode: GraphNode = {
        id: node.id,
        ref: node.data.ref,
        type: node.data.nodeType,
        name: node.data.name,
        execution_order: node.data.executionOrder,
        config: node.data.config,
        on_error: node.data.onError,
        retry: node.data.retry,
        type_version: node.data.typeVersion,
      };
      if (node.parentId) graphNode.parent = node.parentId;
      return graphNode;
    }),
    edges: edges.map((edge) => ({
      id: edge.id,
      source: { node_id: edge.source, port: edge.sourceHandle || "main" },
      target: { node_id: edge.target, port: edge.targetHandle || "main" },
    })),
    settings,
  };
  if (notes.length > 0) graph.notes = notes.map(noteFromFlow);
  return graph;
}

function noteFromFlow(note: FlowNoteShape): GraphNote {
  return {
    id: note.id,
    position: { x: note.position.x, y: note.position.y },
    size: { width: note.width, height: note.height },
    text: note.data.text,
  };
}

type Port = { port: string; coarse_type?: string };

export type ConnectionCatalogItem = {
  type: string;
  inputs: readonly Port[];
  outputs: readonly Port[];
};

export type ConnectionEnds = {
  source: string | null;
  target: string | null;
  sourceHandle?: string | null;
  targetHandle?: string | null;
};

function portName(handle: string | null | undefined): string {
  return handle ? handle : "main";
}

export const VALIDATION_PAUSE_MS = 500;

export function validationContentKey(graph: Graph): string {
  return JSON.stringify({
    nodes: graph.nodes,
    edges: graph.edges,
    settings: graph.settings,
  });
}

/** A draft load validates immediately. Later content edits wait out one pause. */
export function validationDelay(opened: boolean): number {
  return opened ? 0 : VALIDATION_PAUSE_MS;
}

export function validationResultApplies(validated: Graph, latest: Graph | null): boolean {
  return latest != null && validationContentKey(validated) === validationContentKey(latest);
}

function catalogPort(
  graph: Pick<Graph, "nodes">,
  catalog: readonly ConnectionCatalogItem[],
  nodeId: string,
  side: "inputs" | "outputs",
  port: string,
) {
  const type = graph.nodes.find((node) => node.id === nodeId)?.type;
  return catalog.find((item) => item.type === type)?.[side].find((p) => p.port === port);
}

function compatible(output: Port, input: Port) {
  const outType = output.coarse_type ?? "unknown";
  const inType = input.coarse_type ?? "unknown";
  return outType === "unknown" || inType === "unknown" || outType === inType;
}

export function connectionAllowed(
  graph: Pick<Graph, "nodes" | "edges">,
  catalog: readonly ConnectionCatalogItem[],
  connection: ConnectionEnds,
): boolean {
  if (!connection.source || !connection.target || connection.source === connection.target)
    return false;
  const sourcePort = portName(connection.sourceHandle);
  const targetPort = portName(connection.targetHandle);
  const output = catalogPort(graph, catalog, connection.source, "outputs", sourcePort);
  const input = catalogPort(graph, catalog, connection.target, "inputs", targetPort);
  if (!output || !input || !compatible(output, input)) return false;

  const duplicate = graph.edges.some(
    (edge) =>
      edge.source.node_id === connection.source &&
      edge.target.node_id === connection.target &&
      edge.source.port === sourcePort &&
      edge.target.port === targetPort,
  );
  return !duplicate;
}

export function outputTargetTypes<T extends ConnectionCatalogItem>(
  graph: Pick<Graph, "nodes" | "edges">,
  catalog: readonly T[],
  sourceId: string,
  sourceHandle: string | null,
): T[] {
  const output = catalogPort(graph, catalog, sourceId, "outputs", portName(sourceHandle));
  if (!output) return [];
  return catalog.filter((spec) => spec.inputs.some((input) => compatible(output, input)));
}

/** Types that can accept the source and continue to the target on a normal output. */
export function insertableTypes<T extends ConnectionCatalogItem & { trigger?: boolean }>(
  graph: Pick<Graph, "nodes" | "edges">,
  catalog: readonly T[],
  { source, target }: Pick<GraphEdge, "source" | "target">,
): T[] {
  const input = catalogPort(graph, catalog, target.node_id, "inputs", target.port);
  if (!input) return [];
  return outputTargetTypes(graph, catalog, source.node_id, source.port).filter(
    (spec) =>
      !spec.trigger &&
      spec.outputs.some((output) => output.port !== "error" && compatible(output, input)),
  );
}

/** Problems the server named as blocking a refused run or publish (`CHANNEL_GRAPH_INVALID`). */
export function refusedProblems(error: unknown): GraphProblem[] {
  if (!(error instanceof ApiError) || error.code !== "CHANNEL_GRAPH_INVALID") return [];
  const problems = error.extensions.problems;
  return Array.isArray(problems) ? (problems as GraphProblem[]) : [];
}

const SUBCHANNEL_TYPES = new Set<string>(SUBCHANNEL_PARAM_TYPES);

const CALL_CHANNEL_OUTPUT_SCHEMA: SchemaObject = {
  type: "object",
  additionalProperties: false,
  required: ["job_id", "channel_id", "version", "outcome", "result"],
  properties: {
    job_id: { type: "string" },
    channel_id: { type: "string" },
    version: { type: "integer" },
    outcome: { type: "string", enum: ["completed", "skipped"] },
    result: {},
  },
};

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function matchesSubchannelType(value: unknown, type: SubchannelParamType): boolean {
  switch (type) {
    case "string":
      return typeof value === "string";
    case "integer":
      return typeof value === "number" && Number.isInteger(value);
    case "number":
      return typeof value === "number" && Number.isFinite(value);
    case "boolean":
      return typeof value === "boolean";
    case "object":
      return isPlainRecord(value);
    case "array":
      return Array.isArray(value);
    case "dataset":
      return (
        isPlainRecord(value) &&
        typeof value.dataset_id === "string" &&
        Array.isArray(value.columns) &&
        typeof value.count === "number" &&
        Number.isInteger(value.count)
      );
  }
}

/** Client-side output schema refinement for instant `templateScope` autocomplete before server validation resolves. */
export function localSubchannelOutputSchema(
  nodeType: string,
  config: Record<string, unknown>,
): SchemaObject | null {
  if (nodeType === "action.call_channel") return CALL_CHANNEL_OUTPUT_SCHEMA;
  if (nodeType !== "trigger.subchannel") return null;
  const raw = Array.isArray(config.input) ? config.input : [];
  const properties: Record<string, SchemaObject> = {};
  const required: string[] = [];
  const seen = new Set<string>();
  for (const item of raw) {
    if (!isPlainRecord(item)) continue;
    const name = typeof item.name === "string" ? item.name : "";
    const type = typeof item.type === "string" ? item.type : "";
    if (!SUBCHANNEL_PARAM_NAME_RE.test(name) || seen.has(name) || !SUBCHANNEL_TYPES.has(type))
      continue;
    seen.add(name);
    const isReq = item.required !== false;
    const hasDefault =
      !isReq && type !== "dataset" && Object.prototype.hasOwnProperty.call(item, "default");
    properties[name] = subchannelParamSchema({
      name,
      type: type as (typeof SUBCHANNEL_PARAM_TYPES)[number],
      required: isReq,
      hasDefault,
      defaultValue: item.default,
      description: "",
    });
    if (isReq || hasDefault) required.push(name);
  }
  return {
    type: "object",
    additionalProperties: false,
    properties,
    required,
  };
}

/** Instant client-side subchannel validation problems mirrored prior to server round-trip. */
export function localSubchannelProblems(
  nodes: readonly Pick<GraphNode, "id" | "type" | "config">[],
  currentChannelId?: string | null,
): GraphProblem[] {
  const found: GraphProblem[] = [];
  const triggers = nodes.filter((node) => node.type.startsWith("trigger."));
  const hasSubchannelTrigger = triggers.length === 1 && triggers[0]?.type === "trigger.subchannel";

  for (const node of nodes) {
    if (node.type === "action.return" && !hasSubchannelTrigger) {
      found.push({
        code: "CHANNEL_NODE_CONFIG_INVALID",
        node_id: node.id,
        edge_id: null,
        path: [],
        detail: "Return requires a Sub-channel Trigger",
        severity: "error",
      });
    } else if (node.type === "trigger.subchannel") {
      const raw = Array.isArray(node.config.input) ? node.config.input : [];
      const seen = new Map<string, { type: string; required: boolean; hasDefault: boolean }>();
      raw.forEach((item, index) => {
        if (!isPlainRecord(item)) return;
        const name = typeof item.name === "string" ? item.name : "";
        const type = typeof item.type === "string" ? item.type : "";
        const isReq = item.required !== false;
        const hasDefault =
          !isReq && type !== "dataset" && Object.prototype.hasOwnProperty.call(item, "default");
        if (!SUBCHANNEL_PARAM_NAME_RE.test(name)) {
          found.push({
            code: "CHANNEL_NODE_CONFIG_INVALID",
            node_id: node.id,
            edge_id: null,
            path: ["input", index, "name"],
            detail: "Parameter name must match ^[A-Za-z_][A-Za-z0-9_]*$ (1 to 64 characters)",
            severity: "error",
          });
        } else if (seen.has(name)) {
          found.push({
            code: "CHANNEL_NODE_CONFIG_INVALID",
            node_id: node.id,
            edge_id: null,
            path: ["input", index, "name"],
            detail: `Duplicate sub-channel parameter name: ${name}`,
            severity: "error",
          });
        } else if (SUBCHANNEL_TYPES.has(type)) {
          seen.set(name, { type: type as SubchannelParamType, required: isReq, hasDefault });
        }
        if (Object.prototype.hasOwnProperty.call(item, "default")) {
          if (isReq || type === "dataset") {
            found.push({
              code: "CHANNEL_NODE_CONFIG_INVALID",
              node_id: node.id,
              edge_id: null,
              path: ["input", index, "default"],
              detail: isReq
                ? "Required parameter may not declare a default value"
                : "Dataset parameter may not declare a default value",
              severity: "error",
            });
          } else if (
            SUBCHANNEL_TYPES.has(type) &&
            !matchesSubchannelType(item.default, type as SubchannelParamType)
          ) {
            found.push({
              code: "CHANNEL_NODE_CONFIG_INVALID",
              node_id: node.id,
              edge_id: null,
              path: ["input", index, "default"],
              detail: `Default value for '${name}' does not match type ${type}`,
              severity: "error",
            });
          }
        }
      });
      if (isPlainRecord(node.config.sample_input)) {
        for (const [paramName, sampleVal] of Object.entries(node.config.sample_input)) {
          const decl = seen.get(paramName);
          if (!decl) {
            found.push({
              code: "CHANNEL_NODE_CONFIG_INVALID",
              node_id: node.id,
              edge_id: null,
              path: ["sample_input", paramName],
              detail: `sample_input names an undeclared parameter: ${paramName}`,
              severity: "error",
            });
            continue;
          }
          if (sampleVal === null && !decl.required && !decl.hasDefault) continue;
          if (!matchesSubchannelType(sampleVal, decl.type as SubchannelParamType)) {
            found.push({
              code: "CHANNEL_NODE_CONFIG_INVALID",
              node_id: node.id,
              edge_id: null,
              path: ["sample_input", paramName],
              detail: `sample_input.${paramName} does not match declared type ${decl.type}`,
              severity: "error",
            });
          }
        }
      }
    } else if (node.type === "action.call_channel") {
      const target =
        typeof node.config.channel_id === "string" ? node.config.channel_id.trim() : "";
      if (!target) {
        found.push({
          code: "CHANNEL_NODE_CONFIG_INVALID",
          node_id: node.id,
          edge_id: null,
          path: ["channel_id"],
          detail: "Sub-channel is required",
          severity: "error",
        });
      } else if (currentChannelId && target === currentChannelId) {
        found.push({
          code: "CHANNEL_REFERENCE_UNRESOLVED",
          node_id: node.id,
          edge_id: null,
          path: ["channel_id"],
          detail: "A Data Channel cannot call itself as a sub-channel",
          severity: "error",
        });
      }
    }
  }
  return found;
}

// JSON objects can come back from storage in a different key order.
export function graphKey(graph: Graph): string {
  return JSON.stringify(graph, (_, value) =>
    value && typeof value === "object" && !Array.isArray(value)
      ? Object.fromEntries(
          Object.keys(value)
            .sort()
            .map((key) => [key, value[key]]),
        )
      : value,
  );
}
