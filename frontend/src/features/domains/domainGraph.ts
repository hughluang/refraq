import type { DomainRelationsResponse, RelationEntity } from "./types";

export const FOCUS_MODE_THRESHOLD = 60;
export const HUB_LABEL_DEGREE_LIMIT = 4;

export function countEdgeKindDegrees(
  edges: readonly GraphEdge[],
  kind: GraphEdgeKind,
): Map<string, number> {
  const degrees = new Map<string, number>();
  for (const edge of edges) {
    if (edge.kind !== kind) continue;
    degrees.set(edge.source, (degrees.get(edge.source) ?? 0) + 1);
    degrees.set(edge.target, (degrees.get(edge.target) ?? 0) + 1);
  }
  return degrees;
}

export type RelationFilter =
  | "all"
  | "entity_references"
  | "channel_relations"
  | "cross_domain";

export type GraphNode =
  | {
      kind: "entity";
      id: string;
      name: string;
      tableName: string;
      description: string;
      status: RelationEntity["status"];
      inDomain: boolean;
      domainId: string | null;
      domainName: string | null;
      dimmed: boolean;
      failing: false;
    }
  | {
      kind: "channel";
      id: string;
      name: string;
      description: string | null;
      active: boolean;
      inDomain: boolean;
      domainId: string | null;
      domainName: string | null;
      dimmed: boolean;
      failing: boolean;
    };

export type GraphEdgeKind =
  | "entity_reference"
  | "channel_entity"
  | "channel_call";

export type GraphEdge = {
  id: string;
  kind: GraphEdgeKind;
  source: string;
  target: string;
  attributes: string[];
  role?: "read" | "write";
};

export type DomainGraph = {
  rootDomainId: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
  neighbors: ReadonlyMap<string, ReadonlySet<string>>;
};

export function nodeMatchesQuery(node: GraphNode, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  if (node.name.toLowerCase().includes(q)) return true;
  if (node.domainName && node.domainName.toLowerCase().includes(q)) return true;
  if (node.kind === "entity") {
    return (
      node.tableName.toLowerCase().includes(q) ||
      node.description.toLowerCase().includes(q)
    );
  }
  return Boolean(node.description && node.description.toLowerCase().includes(q));
}

function buildNeighborIndex(
  nodeIds: Iterable<string>,
  edges: readonly GraphEdge[],
): Map<string, Set<string>> {
  const neighbors = new Map<string, Set<string>>();
  for (const id of nodeIds) {
    neighbors.set(id, new Set());
  }
  for (const edge of edges) {
    neighbors.get(edge.source)?.add(edge.target);
    neighbors.get(edge.target)?.add(edge.source);
  }
  return neighbors;
}

export function buildDomainGraph(
  relations: DomainRelationsResponse,
  options?: {
    filter?: RelationFilter;
    includeIsolated?: boolean;
  },
): DomainGraph {
  const filter = options?.filter ?? "all";
  const includeIsolated = options?.includeIsolated ?? false;

  const allNodes: GraphNode[] = [
    ...relations.entities.map(
      (e): GraphNode => ({
        kind: "entity",
        id: e.id,
        name: e.name,
        tableName: e.table_name,
        description: e.description,
        status: e.status,
        inDomain: e.in_domain,
        domainId: e.domain?.id ?? e.domain_id ?? null,
        domainName: e.domain?.name ?? null,
        dimmed: e.status === "not_serving" || e.status === "deprecated",
        failing: false,
      }),
    ),
    ...relations.channels.map(
      (c): GraphNode => ({
        kind: "channel",
        id: c.id,
        name: c.name,
        description: c.description,
        active: c.active,
        inDomain: c.in_domain,
        domainId: c.domain?.id ?? c.domain_id ?? null,
        domainName: c.domain?.name ?? null,
        dimmed: !c.active,
        failing: c.persistently_failing,
      }),
    ),
  ];

  const nodeById = new Map(allNodes.map((n) => [n.id, n]));
  const allEdges: GraphEdge[] = [];
  const entityRefs = new Map<string, GraphEdge>();

  for (const ref of relations.entity_references) {
    if (!nodeById.has(ref.entity_id) || !nodeById.has(ref.target_entity_id)) {
      continue;
    }
    const key = `ref:entity:${ref.entity_id}->${ref.target_entity_id}`;
    const label = ref.attribute_display_name || ref.attribute_name;
    let existing = entityRefs.get(key);
    if (!existing) {
      existing = {
        id: key,
        kind: "entity_reference",
        source: ref.entity_id,
        target: ref.target_entity_id,
        attributes: [],
      };
      entityRefs.set(key, existing);
      allEdges.push(existing);
    }
    if (!existing.attributes.includes(label)) {
      existing.attributes.push(label);
    }
  }

  const seenCalls = new Set<string>();
  for (const call of relations.channel_calls) {
    if (!nodeById.has(call.channel_id) || !nodeById.has(call.target_channel_id)) {
      continue;
    }
    const key = `call:channel:${call.channel_id}->${call.target_channel_id}`;
    if (seenCalls.has(key)) continue;
    seenCalls.add(key);
    allEdges.push({
      id: key,
      kind: "channel_call",
      source: call.channel_id,
      target: call.target_channel_id,
      attributes: [],
    });
  }

  const seenChannelEntity = new Set<string>();
  for (const edge of relations.edges) {
    if (!nodeById.has(edge.channel_id) || !nodeById.has(edge.entity_id)) {
      continue;
    }
    const source = edge.role === "write" ? edge.channel_id : edge.entity_id;
    const target = edge.role === "write" ? edge.entity_id : edge.channel_id;
    const key = `ce:${edge.role}:${source}->${target}`;
    if (seenChannelEntity.has(key)) continue;
    seenChannelEntity.add(key);
    allEdges.push({
      id: key,
      kind: "channel_entity",
      role: edge.role,
      source,
      target,
      attributes: [],
    });
  }

  const filteredEdges = allEdges.filter((edge) => {
    if (filter === "all") return true;
    if (filter === "entity_references") {
      return edge.kind === "entity_reference";
    }
    if (filter === "channel_relations") {
      return edge.kind === "channel_entity" || edge.kind === "channel_call";
    }
    if (filter === "cross_domain") {
      const srcDomain = nodeById.get(edge.source)?.domainId ?? null;
      const tgtDomain = nodeById.get(edge.target)?.domainId ?? null;
      return srcDomain !== tgtDomain;
    }
    return true;
  });

  const activeNodeIds = new Set<string>();
  for (const edge of filteredEdges) {
    activeNodeIds.add(edge.source);
    activeNodeIds.add(edge.target);
  }

  const nodes =
    includeIsolated || filter === "all"
      ? includeIsolated
        ? allNodes
        : allNodes.filter((n) => activeNodeIds.has(n.id))
      : allNodes.filter((n) => activeNodeIds.has(n.id));

  const neighbors = buildNeighborIndex(
    nodes.map((n) => n.id),
    filteredEdges,
  );

  return {
    rootDomainId: relations.domain.id,
    nodes,
    edges: filteredEdges,
    neighbors,
  };
}

export function extractOneHopNeighborhood(
  graph: DomainGraph,
  focusNodeId: string,
): DomainGraph {
  const neighborSet = graph.neighbors.get(focusNodeId);
  if (!neighborSet) {
    const solo = graph.nodes.filter((n) => n.id === focusNodeId);
    return {
      rootDomainId: graph.rootDomainId,
      nodes: solo,
      edges: [],
      neighbors: buildNeighborIndex(
        solo.map((n) => n.id),
        [],
      ),
    };
  }

  const keepIds = new Set<string>([focusNodeId, ...neighborSet]);
  const nodes = graph.nodes.filter((n) => keepIds.has(n.id));
  const edges = graph.edges.filter(
    (e) => e.source === focusNodeId || e.target === focusNodeId,
  );

  return {
    rootDomainId: graph.rootDomainId,
    nodes,
    edges,
    neighbors: buildNeighborIndex(
      nodes.map((n) => n.id),
      edges,
    ),
  };
}
