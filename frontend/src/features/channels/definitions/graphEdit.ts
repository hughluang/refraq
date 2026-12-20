import { connectionAllowed, newGraphId } from "./graphValidation";
import { frameLinkAllowed } from "./frameLink";
import { LOOP_BODY_DETAIL_KEYS } from "./problemLabel";
import type { Graph, GraphNode, GraphEdge, NodeTypeSpec } from "./types";

type End = GraphEdge["source"];
type Destination =
  | { kind: "port"; source: End }
  | { kind: "edge"; id: string }
  | { kind: "unlinked" };
export type Edit =
  | { kind: "place"; node: GraphNode; at: Destination; output?: string }
  | { kind: "order"; id: string; to: string }
  | { kind: "delete"; ids: string[] }
  | { kind: "connect"; source: End; target: End };
type Change = {
  graph: Graph;
  confirm?: "scope" | "group" | "disconnect";
  choices?: string[];
  count?: number;
};
const priority = (a: GraphNode, b: GraphNode) =>
  a.execution_order - b.execution_order || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
const from = (e: GraphEdge) => e.source.node_id;
const to = (e: GraphEdge) => e.target.node_id;
const wire = (source: End, target: End): GraphEdge => ({ source, target, id: newGraphId("ed") });

export function descendants(graph: Graph, ids: readonly string[]) {
  const all = new Set(ids);
  const children = new Map<string, string[]>();
  for (const n of graph.nodes)
    if (n.parent) children.set(n.parent, [...(children.get(n.parent) ?? []), n.id]);
  for (const id of all) for (const child of children.get(id) ?? []) all.add(child);
  return all;
}

export function branches(graph: Graph) {
  const byId = new Map(graph.nodes.map((n) => [n.id, n]));
  const incoming = new Map<string, number>();
  const groups = new Map<string, GraphNode[]>();
  for (const edge of graph.edges) {
    const node = byId.get(to(edge));
    if (!node) continue;
    incoming.set(node.id, (incoming.get(node.id) ?? 0) + 1);
    const key = JSON.stringify([from(edge), edge.source.port]);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(node);
  }
  const result = new Map<string, GraphNode[]>();
  for (const group of groups.values()) {
    if (
      group.length < 2 ||
      group.some((n) => incoming.get(n.id) !== 1 || n.parent !== group[0].parent)
    )
      continue;
    group.sort(priority);
    for (const n of group) result.set(n.id, group);
  }
  return result;
}

// Preserve unrelated relative priorities even when imported priorities tie.
function sequence(graph: Graph, ordered: GraphNode[]): Graph {
  const ranks = new Map(ordered.map((n, i) => [n.id, i]));
  return { ...graph, nodes: graph.nodes.map((n) => ({ ...n, execution_order: ranks.get(n.id)! })) };
}

export function appendNodes(graph: Graph, added: GraphNode[]) {
  const base = graph.nodes.reduce((max, n) => Math.max(max, n.execution_order), -1) + 1;
  const nodes = [...added].sort(priority);
  if (!Number.isSafeInteger(base + nodes.length - 1))
    return sequence({ ...graph, nodes: [...graph.nodes, ...added] }, [
      ...[...graph.nodes].sort(priority),
      ...nodes,
    ]);
  const orders = new Map(nodes.map((n, i) => [n.id, i + base]));
  return {
    ...graph,
    nodes: [...graph.nodes, ...added.map((n) => ({ ...n, execution_order: orders.get(n.id)! }))],
  };
}

export function linkProblem(
  graph: Graph,
  catalog: readonly NodeTypeSpec[],
  source: End,
  target: End,
): string | null {
  const connection = {
    source: source.node_id,
    target: target.node_id,
    sourceHandle: source.port,
    targetHandle: target.port,
  };
  const specs = new Map(catalog.map((s) => [s.type, s]));
  const frame = frameLinkAllowed(
    graph.nodes.map((n) => ({
      id: n.id,
      parentId: n.parent,
      container: specs.get(n.type)?.container ?? null,
    })),
    connection,
  );
  if (frame) return LOOP_BODY_DETAIL_KEYS[frame] ?? "problems.CHANNEL_GRAPH_EDGE_INVALID";
  if (!connectionAllowed(graph, catalog, connection)) return "problems.CHANNEL_PORT_TYPE_MISMATCH";
  const successors = new Map<string, string[]>();
  for (const edge of graph.edges) {
    if (!successors.has(from(edge))) successors.set(from(edge), []);
    successors.get(from(edge))!.push(to(edge));
  }
  const seen = new Set([target.node_id]);
  for (const id of seen) {
    if (id === source.node_id) return "problems.CHANNEL_GRAPH_CYCLE";
    for (const child of successors.get(id) ?? []) seen.add(child);
  }
  return null;
}

// The same candidate is used for preview and commit. Each edit is atomic.
export function planEdit(
  graph: Graph,
  catalog: readonly NodeTypeSpec[],
  edit: Edit,
): Change | null {
  const find = (id: string) => graph.nodes.find((n) => n.id === id);
  if (edit.kind === "connect") {
    if (linkProblem(graph, catalog, edit.source, edit.target)) return null;
    const edge = wire(edit.source, edit.target);
    const next = { ...graph, edges: [...graph.edges, edge] };
    const group = branches(next).get(to(edge));
    if (!group || group.at(-1)?.id === to(edge)) return { graph: next };
    return {
      graph: sequence(next, [
        ...graph.nodes.filter((n) => n.id !== to(edge)).sort(priority),
        find(to(edge))!,
      ]),
    };
  }
  if (edit.kind === "order") {
    const group = branches(graph).get(edit.id);
    if (!group || edit.to === edit.id || !group.some((n) => n.id === edit.to)) return null;
    const ids = new Set(group.map((n) => n.id));
    const ordered = [...group];
    ordered.splice(
      group.findIndex((n) => n.id === edit.id),
      1,
    );
    ordered.splice(
      group.findIndex((n) => n.id === edit.to),
      0,
      find(edit.id)!,
    );
    return {
      graph: sequence(
        graph,
        [...graph.nodes].sort(priority).map((n) => (ids.has(n.id) ? ordered.shift()! : n)),
      ),
    };
  }
  const specs = new Map(catalog.map((s) => [s.type, s]));
  const moving = edit.kind === "place";
  const ids = moving ? [edit.node.id] : edit.ids;
  const drop = descendants(graph, ids);
  const old = ids.length === 1 ? find(ids[0]) : undefined;
  const incoming = graph.edges.filter((e) => drop.has(to(e)) && !drop.has(from(e)));
  const outgoing = graph.edges.filter((e) => drop.has(from(e)) && !drop.has(to(e)));
  const spec = old && specs.get(old.type);
  const simple =
    old &&
    spec &&
    !spec.trigger &&
    !spec.container &&
    incoming.length <= 1 &&
    outgoing.length <= 1 &&
    !graph.edges.some((e) => from(e) === old.id && to(e) === old.id) &&
    (!outgoing.length ||
      (incoming.length === 1 &&
        outgoing[0].source.port === "main" &&
        graph.edges.filter((e) => to(e) === to(outgoing[0])).length === 1));
  if (moving && old && !simple) return null;
  const rest = graph.nodes.filter((n) => !drop.has(n.id));
  const next: Graph = {
    ...graph,
    nodes: rest,
    edges: graph.edges.filter((e) => !drop.has(from(e)) && !drop.has(to(e))),
  };
  let ordered = [...graph.nodes].sort(priority);
  let bridged = false;
  if (simple && incoming.length && outgoing.length) {
    const a = incoming[0].source,
      b = outgoing[0].target;
    if (!linkProblem(next, catalog, a, b)) {
      next.edges.push(wire(a, b));
      ordered = ordered
        .filter((n) => n.id !== b.node_id)
        .map((n) => (n.id === old.id ? find(b.node_id)! : n));
      bridged = true;
    } else if (moving) return null;
  }
  ordered = ordered.filter((n) => !drop.has(n.id));
  if (!moving) {
    const notes = graph.notes?.filter((n) => !drop.has(n.id));
    if (notes?.length) next.notes = notes;
    else delete next.notes;
    const group = graph.nodes.some((n) => n.parent && drop.has(n.parent));
    return {
      graph: bridged ? sequence(next, ordered) : next,
      count: drop.size,
      confirm: group ? "group" : !bridged && outgoing.length ? "disconnect" : undefined,
    };
  }
  const { node, at } = edit;
  const type = specs.get(node.type);
  if (!type || (type.trigger && graph.nodes.some((n) => specs.get(n.type)?.trigger))) return null;
  if (at.kind === "unlinked") return old ? null : { graph: appendNodes(graph, [node]) };
  const edge = at.kind === "edge" ? next.edges.find((e) => e.id === at.id) : undefined;
  const source = at.kind === "port" ? at.source : edge?.source;
  if (!source || !type.inputs.length) return null;
  const upstream = next.nodes.find((n) => n.id === source.node_id);
  if (
    !upstream ||
    (old &&
      incoming[0] &&
      from(incoming[0]) === upstream.id &&
      incoming[0].source.port === source.port &&
      !edge)
  )
    return null;
  const parent =
    specs.get(upstream.type)?.container && source.port === "each" ? upstream.id : upstream.parent;
  const placed = { ...node };
  if (parent) placed.parent = parent;
  else delete placed.parent;
  next.nodes = old ? graph.nodes.map((n) => (n.id === node.id ? placed : n)) : [...rest, placed];
  if (edge) next.edges = next.edges.filter((e) => e.id !== edge.id);
  const end = (port: string) => ({ node_id: node.id, port });
  const input = end(type.inputs[0].port);
  if (linkProblem(next, catalog, source, input)) return null;
  next.edges.push(wire(source, input));
  if (edge) {
    const outputs = type.outputs
      .filter((p) => p.port !== "error" && !linkProblem(next, catalog, end(p.port), edge.target))
      .map((p) => p.port);
    if (outputs.length > 1 && !edit.output) return { graph, choices: outputs };
    const output = edit.output ?? outputs[0];
    if (!output || !outputs.includes(output)) return null;
    next.edges.push(wire(end(output), edge.target));
    ordered.splice(
      ordered.findIndex((n) => n.id === to(edge)),
      0,
      placed,
    );
  } else ordered.push(placed);
  return {
    graph: sequence(next, ordered),
    confirm: old && old.parent !== parent ? "scope" : undefined,
  };
}
