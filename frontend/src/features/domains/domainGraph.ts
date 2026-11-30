import type { DomainPanorama, PanoramaEntity } from "./types";

export type GraphRegion = { id: string; name: string; parentId: string | null };

export type GraphNode =
  | {
      kind: "entity";
      id: string;
      name: string;
      tableName: string;
      description: string;
      status: PanoramaEntity["status"];
      inDomain: boolean;
      domainName: string | null;
      parentId: string | null;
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
      domainName: string | null;
      parentId: string | null;
      dimmed: boolean;
      failing: boolean;
    };

export type GraphEdge = {
  id: string;
  kind: "reference" | "flow";
  source: string;
  target: string;
  attributes: string[];
};

export type DomainGraph = {
  regions: GraphRegion[];
  nodes: GraphNode[];
  edges: GraphEdge[];
  neighbors: ReadonlyMap<string, ReadonlySet<string>>;
};

export function nodeMatchesQuery(node: GraphNode, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  if (node.name.toLowerCase().includes(q)) return true;
  return (
    node.kind === "entity" &&
    (node.tableName.toLowerCase().includes(q) ||
      node.description.toLowerCase().includes(q))
  );
}

export function buildDomainGraph(panorama: DomainPanorama): DomainGraph {
  const sortedSubs = [...panorama.subdomains].sort(
    (a, b) => a.sort_order - b.sort_order || a.name.localeCompare(b.name) || a.id.localeCompare(b.id),
  );
  const directs = sortedSubs.filter((s) => s.parent_id === panorama.domain.id);
  const regions: GraphRegion[] = [];
  const regionIds = new Set<string>();
  for (const direct of directs) {
    regions.push({ id: direct.id, name: direct.name, parentId: null });
    regionIds.add(direct.id);
    for (const grand of sortedSubs) {
      if (grand.parent_id !== direct.id) continue;
      regions.push({ id: grand.id, name: grand.name, parentId: direct.id });
      regionIds.add(grand.id);
    }
  }

  const regionOf = (inDomain: boolean, domainId: string | null) =>
    inDomain && domainId && regionIds.has(domainId) ? domainId : null;

  const nodes: GraphNode[] = [
    ...panorama.entities.map((e): GraphNode => ({
      kind: "entity",
      id: e.id,
      name: e.name,
      tableName: e.table_name,
      description: e.description,
      status: e.status,
      inDomain: e.in_domain,
      domainName: e.domain?.name ?? null,
      parentId: regionOf(e.in_domain, e.domain_id),
      dimmed: e.status === "not_serving" || e.status === "deprecated",
      failing: false,
    })),
    ...panorama.channels.map((c): GraphNode => ({
      kind: "channel",
      id: c.id,
      name: c.name,
      description: c.description,
      active: c.active,
      inDomain: c.in_domain,
      domainName: c.domain?.name ?? null,
      parentId: regionOf(c.in_domain, c.domain_id),
      dimmed: !c.active,
      failing: c.persistently_failing,
    })),
  ];

  const nodeIds = new Set(nodes.map((n) => n.id));
  const edges: GraphEdge[] = [];
  const entityRefs = new Map<string, GraphEdge>();

  for (const ref of panorama.entity_references) {
    if (!nodeIds.has(ref.entity_id) || !nodeIds.has(ref.target_entity_id)) continue;
    const key = `ref:entity:${ref.entity_id}->${ref.target_entity_id}`;
    const label = ref.attribute_display_name || ref.attribute_name;
    let existing = entityRefs.get(key);
    if (!existing) {
      existing = { id: key, kind: "reference", source: ref.entity_id, target: ref.target_entity_id, attributes: [] };
      entityRefs.set(key, existing);
      edges.push(existing);
    }
    if (!existing.attributes.includes(label)) existing.attributes.push(label);
  }

  const seenCalls = new Set<string>();
  for (const call of panorama.channel_calls) {
    if (!nodeIds.has(call.channel_id) || !nodeIds.has(call.target_channel_id)) continue;
    const key = `ref:channel:${call.channel_id}->${call.target_channel_id}`;
    if (seenCalls.has(key)) continue;
    seenCalls.add(key);
    edges.push({ id: key, kind: "reference", source: call.channel_id, target: call.target_channel_id, attributes: [] });
  }

  const seenFlow = new Set<string>();
  for (const edge of panorama.edges) {
    if (!nodeIds.has(edge.channel_id) || !nodeIds.has(edge.entity_id)) continue;
    const source = edge.role === "write" ? edge.channel_id : edge.entity_id;
    const target = edge.role === "write" ? edge.entity_id : edge.channel_id;
    const key = `flow:${edge.role}:${source}->${target}`;
    if (seenFlow.has(key)) continue;
    seenFlow.add(key);
    edges.push({ id: key, kind: "flow", source, target, attributes: [] });
  }

  const neighbors = new Map<string, Set<string>>();
  for (const id of nodeIds) neighbors.set(id, new Set());
  for (const edge of edges) {
    neighbors.get(edge.source)?.add(edge.target);
    neighbors.get(edge.target)?.add(edge.source);
  }

  return { regions, nodes, edges, neighbors };
}
