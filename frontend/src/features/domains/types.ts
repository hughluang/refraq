export type DomainBreadcrumb = {
  id: string;
  name: string;
};

export type DomainRef = {
  id: string;
  name: string;
  path: DomainBreadcrumb[];
};

export type Domain = {
  id: string;
  name: string;
  description: string | null;
  parent_id: string | null;
  sort_order: number;
  created_at: string;
  updated_at: string;
};

export type DomainTreeNode = {
  id: string;
  name: string;
  description: string | null;
  parent_id: string | null;
  sort_order: number;
  depth: number;
  path: DomainBreadcrumb[];
  direct_entity_count: number;
  direct_channel_count: number;
  entity_count: number;
  channel_count: number;
  children: DomainTreeNode[];
};

export type DomainTreeResponse = {
  domains: DomainTreeNode[];
  uncategorized_entity_count: number;
  uncategorized_channel_count: number;
};

export type DomainLandscapeResponse = {
  domains: { id: string; name: string; parent_id: string | null }[];
  assets: {
    id: string;
    name: string;
    description: string | null;
    kind: "entity" | "channel";
    domain_id: string | null;
    status: "serving" | "not_serving" | "active" | "inactive" | "draft";
  }[];
  edges: {
    source: string;
    target: string;
    kind: "reference" | "read" | "write" | "call";
    attributes: string[];
  }[];
};

export type LandscapeActivityItem = {
  id: string;
  calls_7d: number;
  row_estimate: number | null;
  runs_7d: number;
  rows_written_7d: number;
};

export type DomainLandscapeActivityResponse = {
  assets: LandscapeActivityItem[];
};

export type DomainCreateBody = {
  name: string;
  description?: string | null;
  parent_id?: string | null;
};

export type DomainPatchBody = {
  name?: string;
  description?: string | null;
  parent_id?: string | null;
};

export type DomainReorderBody = {
  parent_id: string | null;
  ordered_ids: string[];
};

export type DomainReorderResponse = {
  domains: Domain[];
};

export type DomainTransferBody = {
  target_domain_id: string | null;
  move_subdomains: boolean;
  move_entities: boolean;
  move_channels: boolean;
  delete_source: boolean;
};

export type DomainTransferResponse = {
  moved_subdomain_count: number;
  moved_entity_count: number;
  moved_channel_count: number;
  deleted: boolean;
};

export type FlatDomainOption = {
  id: string;
  name: string;
  depth: number;
  pathLabel: string;
  entity_count: number;
  channel_count: number;
};

export function flattenDomainTree(
  nodes: DomainTreeNode[],
  excludeSubtreeId?: string,
): FlatDomainOption[] {
  const result: FlatDomainOption[] = [];
  function walk(list: DomainTreeNode[]) {
    for (const node of list) {
      if (excludeSubtreeId && node.id === excludeSubtreeId) continue;
      result.push({
        id: node.id,
        name: node.name,
        depth: node.depth,
        pathLabel: node.path.map((p) => p.name).join(" / "),
        entity_count: node.entity_count,
        channel_count: node.channel_count,
      });
      if (node.children.length > 0) {
        walk(node.children);
      }
    }
  }
  walk(nodes);
  return result;
}
