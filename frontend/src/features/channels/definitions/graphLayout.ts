import ELK, { type ElkNode, type ElkPort } from "elkjs/lib/elk.bundled.js";

import {
  CARD_HEIGHT,
  CARD_WIDTH,
  FRAME_MIN_HEIGHT,
  FRAME_MIN_WIDTH,
  FRAME_PAD,
} from "@/features/channels/definitions/portLayout";
import type { GraphEdge } from "./types";

type Point = { x: number; y: number };
type LayoutPort = {
  port: string;
  /** Exact handle offset from the node's top-left; otherwise evenly spaced. */
  offset?: Point;
};
export type LayoutNode = {
  id: string;
  parent?: string | null;
  order: number;
  trigger: boolean;
  /** Catalog declaration, not a node-type-name heuristic. */
  container?: object | null;
  width?: number;
  height?: number;
  /** Measured title/controls lane; at least LAYOUT_HEADER_HEIGHT is reserved. */
  headerHeight?: number;
  inputs: readonly LayoutPort[];
  outputs: readonly LayoutPort[];
};
export type LayoutPlacement = {
  parentId?: string;
  waiting?: boolean;
  position: Point;
  width: number;
  height: number;
};

/** Reserved title lane above direct children; frame trailing padding uses FRAME_PAD. */
export const LAYOUT_HEADER_HEIGHT = 64;

const options = {
  "elk.algorithm": "layered",
  "elk.direction": "RIGHT",
  "elk.layered.layering.strategy": "LONGEST_PATH_SOURCE",
  "elk.layered.considerModelOrder.strategy": "NODES_AND_EDGES",
  "elk.layered.crossingMinimization.forceNodeModelOrder": "true",
  "elk.layered.crossingMinimization.greedySwitch.type": "OFF",
  "elk.randomSeed": "1",
  "elk.edgeRouting": "ORTHOGONAL",
  "elk.spacing.nodeNode": "48",
  "elk.layered.spacing.nodeNodeBetweenLayers": "72",
  "elk.spacing.componentComponent": "72",
  "elk.padding": "[top=0,left=0,bottom=0,right=0]",
};

/** Node placement only: no edge routes, graph data, notes, or execution priorities are rewritten. */
export async function layoutGraph(input: {
  nodes: readonly LayoutNode[];
  edges: readonly GraphEdge[];
}): Promise<Map<string, LayoutPlacement>> {
  const nodes = [...input.nodes].sort((a, b) => compare(a.id, b.id));
  const edges = [...input.edges].sort((a, b) => compare(a.id, b.id));
  const byId = new Map(nodes.map((node) => [node.id, node]));
  if (byId.size !== nodes.length) throw new Error("Layout requires unique node ids");
  // A malformed hierarchy has no meaningful parent-relative solution. Keep it intact.
  for (const node of nodes) {
    const seen = new Set([node.id]);
    let parent = node.parent;
    while (parent) {
      const ancestor = byId.get(parent);
      if (!ancestor || ancestor.container == null || seen.has(parent)) {
        throw new Error(`Invalid layout parent for ${node.id}`);
      }
      seen.add(parent);
      parent = ancestor.parent;
    }
  }

  const placements = new Map<string, LayoutPlacement>(
    nodes.map((node) => [
      node.id,
      {
        parentId: node.parent ?? undefined,
        position: { x: 0, y: 0 },
        width: dimension(node.width, node.container != null ? FRAME_MIN_WIDTH : CARD_WIDTH),
        height: dimension(node.height, node.container != null ? FRAME_MIN_HEIGHT : CARD_HEIGHT),
      },
    ]),
  );
  const scopes = new Map<string | null, LayoutNode[]>();
  for (const node of nodes) {
    const scope = node.parent || null;
    scopes.set(scope, [...(scopes.get(scope) ?? []), node]);
  }
  const scopeEdges = new Map<string | null, GraphEdge[]>();
  for (const edge of edges) {
    const source = byId.get(edge.source.node_id);
    const target = byId.get(edge.target.node_id);
    if (
      !source ||
      !target ||
      !source.outputs.some((port) => port.port === edge.source.port) ||
      !target.inputs.some((port) => port.port === edge.target.port)
    ) {
      continue;
    }
    const each = source.container != null && edge.source.port === "each";
    const enters = target.parent === source.id;
    if (
      (each && !enters) ||
      (enters && !each) ||
      (!enters && (source.parent || null) !== (target.parent || null))
    ) {
      continue;
    }
    const scope = target.parent || null;
    scopeEdges.set(scope, [...(scopeEdges.get(scope) ?? []), edge]);
  }

  const elk = new ELK();
  // Explicit postorder avoids recursive JS stack growth on deeply nested drafts.
  const pending: (string | null)[] = [null];
  const order: (string | null)[] = [];
  while (pending.length) {
    const scope = pending.pop()!;
    order.push(scope);
    for (const node of scopes.get(scope) ?? []) {
      if (node.container != null) pending.push(node.id);
    }
  }
  for (const scope of order.reverse()) {
    const all = scopes.get(scope) ?? [];
    const links = scopeEdges.get(scope) ?? [];
    const byPriority = (a: LayoutNode, b: LayoutNode) => a.order - b.order || compare(a.id, b.id);
    const outgoing = new Map<string, GraphEdge[]>();
    for (const edge of links) {
      if (!outgoing.has(edge.source.node_id)) outgoing.set(edge.source.node_id, []);
      outgoing.get(edge.source.node_id)!.push(edge);
    }
    for (const [id, list] of outgoing) {
      const ports = byId.get(id)!.outputs.map((p) => p.port);
      list.sort(
        (a, b) =>
          ports.indexOf(a.source.port) - ports.indexOf(b.source.port) ||
          byPriority(byId.get(a.target.node_id)!, byId.get(b.target.node_id)!) ||
          compare(a.id, b.id),
      );
    }
    // Visit a whole branch before its sibling to give ELK a stable model order.
    const visited = new Set<string>();
    const visit = (roots: string[]) => {
      const stack = roots.reverse();
      while (stack.length) {
        const id = stack.pop()!;
        if (visited.has(id)) continue;
        visited.add(id);
        for (const edge of [...(outgoing.get(id) ?? [])].reverse()) stack.push(edge.target.node_id);
      }
    };
    if (scope) visit([scope]);
    else
      visit(
        all
          .filter((n) => n.trigger)
          .sort(byPriority)
          .map((n) => n.id),
      );
    const connected = new Set(visited);
    visit([...all].sort(byPriority).map((n) => n.id));
    const ordered = [...visited].filter((id) => id !== scope).map((id) => byId.get(id)!);
    const header = Math.max(
      LAYOUT_HEADER_HEIGHT,
      dimension(scope === null ? undefined : byId.get(scope)!.headerHeight, LAYOUT_HEADER_HEIGHT),
    );
    let bottom = 0,
      right = 0;
    for (const waiting of [false, true]) {
      const members = ordered.filter((n) => connected.has(n.id) !== waiting);
      if (!members.length) continue;
      const offset = waiting ? bottom + 72 : 0;
      const connections = [...visited]
        .flatMap((id) => outgoing.get(id) ?? [])
        .filter(
          (e) =>
            connected.has(e.source.node_id) !== waiting &&
            connected.has(e.target.node_id) !== waiting,
        );
      const ids = new Map(members.map((node, index) => [node.id, `n${index}`]));
      const ports = new Map<string, string>();
      const children: ElkNode[] = members.map((node) => {
        const size = placements.get(node.id)!;
        const id = ids.get(node.id)!;
        const enginePorts: ElkPort[] = [];
        for (const direction of ["inputs", "outputs"] as const) {
          const sidePorts = node[direction].filter(
            (port) => !(node.container != null && direction === "outputs" && port.port === "each"),
          );
          sidePorts.forEach((port, index) => {
            const portId = `${id}p${enginePorts.length}`;
            ports.set(portKey(node.id, direction, port.port), portId);
            const offset = port.offset ?? {
              x: direction === "inputs" ? 0 : size.width,
              y: (size.height * (index + 1)) / (sidePorts.length + 1),
            };
            if (!Number.isFinite(offset.x) || !Number.isFinite(offset.y)) {
              throw new Error(`Invalid layout port geometry: ${node.id}/${port.port}`);
            }
            enginePorts.push({
              id: portId,
              x: offset.x,
              y: offset.y,
              width: 0,
              height: 0,
              layoutOptions: { "elk.port.side": direction === "inputs" ? "WEST" : "EAST" },
            });
          });
        }
        return {
          id,
          width: size.width,
          height: size.height,
          ports: enginePorts,
          layoutOptions: { "elk.portConstraints": "FIXED_POS" },
        };
      });
      // The parent's inset each handle is an inlet to this scope, never a sibling frame edge.
      if (connections.some((edge) => edge.source.node_id === scope)) {
        children.push({
          id: "inlet",
          width: 0,
          height: 0,
          ports: [
            { id: "inlet-port", width: 0, height: 0, layoutOptions: { "elk.port.side": "EAST" } },
          ],
          layoutOptions: { "elk.portConstraints": "FIXED_SIDE" },
        });
      }
      const laid = await elk.layout({
        id: "scope",
        layoutOptions: options,
        children,
        edges: connections.map((edge, index) => ({
          id: `e${index}`,
          sources: [
            edge.source.node_id === scope
              ? "inlet-port"
              : ports.get(portKey(edge.source.node_id, "outputs", edge.source.port))!,
          ],
          targets: [ports.get(portKey(edge.target.node_id, "inputs", edge.target.port))!],
        })),
      });

      for (const node of members) {
        const placed = laid.children?.find((child) => child.id === ids.get(node.id));
        if (!placed || !Number.isFinite(placed.x) || !Number.isFinite(placed.y)) {
          throw new Error(`ELK returned no finite placement for ${node.id}`);
        }
        const geometry = placements.get(node.id)!;
        if (waiting) geometry.waiting = true;
        geometry.position = {
          x: placed.x! + (scope === null ? 0 : FRAME_PAD),
          y: offset + placed.y! + (scope === null ? 0 : header),
        };
        right = Math.max(right, geometry.position.x + geometry.width);
        bottom = Math.max(bottom, geometry.position.y + geometry.height);
      }
    }
    if (scope !== null) {
      const frame = placements.get(scope)!;
      frame.width = Math.max(FRAME_MIN_WIDTH, right + FRAME_PAD);
      frame.height = Math.max(FRAME_MIN_HEIGHT, bottom + FRAME_PAD, header + FRAME_PAD);
    }
  }
  return placements;
}

function dimension(value: number | undefined, fallback: number): number {
  if (value === undefined) return fallback;
  if (!Number.isFinite(value) || value <= 0)
    throw new Error("Layout dimensions must be finite and positive");
  return value;
}

function portKey(node: string, direction: string, port: string): string {
  return JSON.stringify([node, direction, port]);
}

function compare(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}
