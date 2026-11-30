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

export type DomainCreateBody = {
  name: string;
  description?: string | null;
  parent_id?: string | null;
  sort_order?: number;
};

export type DomainPatchBody = {
  name?: string;
  description?: string | null;
  parent_id?: string | null;
  sort_order?: number;
};

export type PanoramaDomainRef = {
  id: string;
  name: string;
};

export type PanoramaEntity = {
  id: string;
  name: string;
  table_name: string;
  description: string;
  domain_id: string | null;
  in_domain: boolean;
  domain: PanoramaDomainRef | null;
  status: "not_serving" | "serving" | "deprecated";
  publish_status: "unpublished" | "publishing" | "published" | null;
  version: number | null;
  attribute_count: number;
};

export type PanoramaChannel = {
  id: string;
  name: string;
  description: string | null;
  active: boolean;
  domain_id: string | null;
  in_domain: boolean;
  domain: PanoramaDomainRef | null;
  effective_trigger_type: string | null;
  published_version_number: number | null;
  draft_ahead: boolean;
  failure_streak: number;
  persistently_failing: boolean;
};

export type PanoramaEdge = {
  channel_id: string;
  entity_id: string;
  role: "write" | "read";
};

export type PanoramaEntityReference = {
  entity_id: string;
  attribute_name: string;
  attribute_display_name: string | null;
  target_entity_id: string;
};

export type PanoramaChannelCall = {
  channel_id: string;
  target_channel_id: string;
};

export type DomainPanorama = {
  domain: Domain;
  path: DomainBreadcrumb[];
  subdomains: Domain[];
  entities: PanoramaEntity[];
  channels: PanoramaChannel[];
  edges: PanoramaEdge[];
  entity_references: PanoramaEntityReference[];
  channel_calls: PanoramaChannelCall[];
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
